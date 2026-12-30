'use strict';
// One immutable case per fresh browser. No browser cookies, redirects or page-selected headers reach QA.
const fs = require('node:fs');
const http = require('node:http');
const https = require('node:https');
const {chromium} = require('playwright');

const CSP = [
  "default-src 'self'", "script-src 'self' 'unsafe-inline'", "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:", "connect-src 'self'", "object-src 'none'", "frame-src 'none'",
  "worker-src 'none'", "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'",
].join('; ');
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

function readResource(url, budget) {
  return new Promise((resolve, reject) => {
    const client = url.protocol === 'https:' ? https : http;
    const request = client.get(url, {headers:{'Accept-Encoding':'identity'}, agent:false}, response => {
      const status = response.statusCode;
      if (status < 200 || status >= 300 || !['identity',undefined].includes(response.headers['content-encoding'])) {
        response.destroy();
        return reject(new Error(status >= 300 && status < 400 ? 'policy' : 'network'));
      }
      const chunks = [];
      let size = 0;
      response.on('data', data => {
        size += data.length;
        budget.bytes += data.length;
        if (size > 8 * 1024 * 1024 || budget.bytes > 32 * 1024 * 1024) {
          response.destroy(new Error('network'));
          return;
        }
        chunks.push(data);
      });
      response.on('error', reject);
      response.on('end', () => resolve({
        body:Buffer.concat(chunks), type:response.headers['content-type'] || 'application/octet-stream',
        build:response.headers['x-qa-build'], environment:response.headers['x-qa-environment'], status,
      }));
    });
    request.on('error', reject);
    request.setTimeout(5000, () => request.destroy(new Error('network')));
  });
}

async function matches(target, action) {
  // A re-render can replace a previously visible target between two reads.
  if (!await target.isVisible()) return false;
  const options = {timeout:250};
  switch (action.action) {
    case 'assert_visible': return true;
    case 'assert_text': return (await target.innerText(options)).trim() === action.value;
    case 'assert_value': return (await target.inputValue(options)) === action.value;
    case 'assert_checked': return target.isChecked(options);
    default: return false;
  }
}

async function run(browser, spec) {
  const origin = new URL(spec.origin).origin;
  const allowed = new Set(spec.paths);
  const context = await browser.newContext({
    viewport:{width:1366,height:768}, locale:'zh-CN', timezoneId:'Asia/Shanghai',
    serviceWorkers:'block', acceptDownloads:false, permissions:[],
  });
  const budget = {count:0, bytes:0};
  let blocked = '', documents = 0, pending = 0;
  const stop = reason => { if (!blocked || reason === 'policy') blocked = reason; };
  // Chromium never connects directly to websites. Fetch only reviewed same-origin GETs in Node;
  // do not forward cookies, credentials, other browser headers, Set-Cookie or Location.
  await context.routeWebSocket('**/*', socket => {
    stop('policy');
    socket.close();
  });
  await context.route('**/*', async route => {
    const request = route.request();
    pending++;
    try {
      const url = new URL(request.url());
      if (url.origin !== origin || url.username || url.password || !allowed.has(url.pathname + url.search) ||
          request.method() !== 'GET' || request.postData() != null || ++budget.count > 200 ||
          (request.isNavigationRequest() && request.frame().parentFrame())) throw new Error('policy');
      if (blocked) return await route.abort();
      const resource = await readResource(url, budget);
      if (resource.environment !== undefined && !/^(qa|test)$/i.test(resource.environment)) {
        throw new Error('environment');
      }
      const headers = {'content-type':resource.type, 'x-content-type-options':'nosniff',
        'content-security-policy':CSP, 'referrer-policy':'no-referrer', 'cache-control':'no-store'};
      if (request.isNavigationRequest()) {
        if (!/^text\/html(?:;|$)/i.test(resource.type)) throw new Error('policy');
        if (resource.build !== spec.build_id) throw new Error('build');
        documents++;
      }
      await route.fulfill({status:resource.status, headers, body:resource.body});
    } catch (error) {
      stop(['policy', 'build', 'environment'].includes(error.message) ? error.message : 'network');
      await route.abort().catch(() => {});
    } finally {
      pending--;
    }
  });

  const page = await context.newPage();
  page.setDefaultTimeout(3500);
  context.on('page', extra => {
    if (extra !== page) {
      stop('policy');
      extra.close().catch(() => {});
    }
  });
  page.on('download', () => stop('policy'));
  page.on('framenavigated', frame => {
    const url = new URL(frame.url());
    if (frame !== page.mainFrame() || url.origin !== origin || !allowed.has(url.pathname + url.search)) {
      if (!blocked) stop('policy');
    }
  });
  // Also catch actions denied by the browser before they can reach request interception.
  await page.exposeBinding('__qaPolicyDenied', () => stop('policy'));
  await page.addInitScript(() => {
    window.addEventListener('securitypolicyviolation', () => window.__qaPolicyDenied());
  });

  let step = null;
  const unavailable = reason => ({status:'blocked',reason,failed_step:step});
  const current = () => {
    const url = new URL(page.url());
    return url.origin === origin && allowed.has(url.pathname + url.search);
  };
  try {
    await page.goto(origin + spec.case.path, {waitUntil:'domcontentloaded',timeout:10000});
    if (blocked || !documents || !current()) return unavailable(blocked || 'build');
    for (const [index, action] of spec.case.steps.entries()) {
      step = index + 1;
      if (blocked || !current()) return unavailable(blocked || 'policy');
      const target = page.getByTestId(action.target);
      await target.waitFor({state:'visible'});
      switch (action.action) {
        case 'click':
          await target.click();
          break;
        case 'fill':
          await target.fill(action.value);
          break;
        case 'select':
          await target.selectOption({value:action.value});
          break;
        case 'assert_visible':
        case 'assert_text':
        case 'assert_value':
        case 'assert_checked': {
          const final = step === spec.case.steps.length;
          const deadline = Date.now() + (final ? 5000 : 3000);
          const epoch = () => JSON.stringify([documents, budget.count, page.url()]);
          let stableSince = 0, previous = '';
          // Never replay an interaction. The final assertion must stay true on
          // the same page for 400 ms after the last approved resource settles.
          while (true) {
            if (blocked || !current()) return unavailable(blocked || 'policy');
            if (Date.now() >= deadline) {
              if (pending) return unavailable('network');
              throw new Error('assertion');
            }
            const before = epoch();
            let matched = false;
            try {
              matched = (!final || !pending) && await matches(target, action);
            } catch (error) {
              if (error.name !== 'TimeoutError') throw error;
            }
            if (matched && !final) break;
            if (matched && !pending && before === epoch()) {
              if (!stableSince || previous !== before) stableSince = Date.now();
              if (Date.now() - stableSince >= 400) break;
            } else {
              stableSince = 0;
            }
            previous = before;
            await wait(75);
          }
          break;
        }
        default:
          return unavailable('policy');
      }
    }
    if (blocked || pending || !current()) return unavailable(blocked || 'network');
    return {status:'passed', reason:'', failed_step:null, verified_steps:spec.case.steps.length};
  } catch (_) {
    if (!step || blocked || page.isClosed()) return unavailable(blocked || 'network');
    const reason = spec.case.steps[step - 1].action.startsWith('assert_') ? 'assertion' : 'interaction';
    const screenshot = await page.screenshot({
      timeout:3000, animations:'disabled', mask:[page.locator('input,textarea,[contenteditable],[data-qa-private]')],
    }).catch(() => null);
    if (blocked) return unavailable(blocked);
    return {status:'failed',reason,failed_step:step,
      screenshot:screenshot && screenshot.length <= 1024 * 1024 ? screenshot.toString('base64') : null};
  } finally {
    await context.close().catch(() => {});
  }
}

// Authentication remains in the local operator's isolated browser. Only check
// the QA application's published entry and route registration here. No app JS,
// credential, cookies, screenshots or unapproved resources reach Chromium.
async function npsEntry(browser) {
  const origin='https://qa-system3d.wisebeginner3d.com';
  const budget={count:0,bytes:0};
  const context=await browser.newContext({javaScriptEnabled:false,acceptDownloads:false,serviceWorkers:'block'});
  try {
    const get=async path=>{
      const response=await readResource(new URL(path,origin),budget);
      if (response.status!==200 || (response.environment!==undefined &&
          !/^(qa|test)$/i.test(response.environment))) throw Error('environment');
      return response;
    };
    const shell=await get('/');
    if (!/^text\/html\b/i.test(shell.type)) throw Error('entry');
    await context.route('**/*',route=>route.abort());
    const page=await context.newPage();
    page.setDefaultTimeout(5000);
    await page.setContent(shell.body.toString('utf8'),{waitUntil:'domcontentloaded'});
    if (await page.title()!=='智小白3D家用业务' || await page.locator('#app').count()!==1)
      throw Error('entry');
    const pattern=/^\/?static\/js\/app\.([a-f0-9]{8,64})\.js$/;
    const scripts=(await page.locator('script[src]').evaluateAll(nodes=>nodes.map(n=>n.getAttribute('src'))))
      .filter(path=>pattern.test(path));
    if (scripts.length!==1) throw Error('assets');
    const script=await get(scripts[0]);
    if (!/^(?:application|text)\/(?:x-)?javascript\b/i.test(script.type)) throw Error('assets');
    const text=script.body.toString('utf8');
    if (!text.includes('npsOverview') || !text.includes('npsFeedback')) throw Error('routes');
    return {status:'reachable',build:pattern.exec(scripts[0])[1]};
  } catch (error) {
    return {status:'blocked',reason:['environment','network','policy','entry','assets','routes'].includes(error.message)
      ? error.message : 'browser'};
  } finally {
    await context.close();
  }
}

async function main() {
  const probe = process.argv[2] === '--check';
  const entry = process.argv[2] === '--nps-entry';
  const spec = probe || entry ? null : JSON.parse(fs.readFileSync(0,'utf8'));
  const browser = await chromium.launch({
    headless:true, chromiumSandbox:process.platform === 'linux', timeout:10000,
    args:['--disable-background-networking', '--disable-quic', '--disable-component-update',
      '--disable-sync', '--host-resolver-rules=MAP * ~NOTFOUND', '--proxy-server=http://127.0.0.1:1',
      '--proxy-bypass-list=<-loopback>', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'],
  });
  try {
    if (probe) return {ready:true};
    if (entry) return await npsEntry(browser);
    return await run(browser, spec);
  } finally {
    await browser.close();
  }
}
main().then(result => process.stdout.write(JSON.stringify(result))).catch(() => { process.exitCode = 1; });
