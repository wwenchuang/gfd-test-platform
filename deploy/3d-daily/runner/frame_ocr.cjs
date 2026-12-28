'use strict';
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const execFile = require('node:util').promisify(require('node:child_process').execFile);

async function readText(shot, timeout=3000) {
  const match=/^data:image\/(jpeg|jpg|png);base64,(.+)$/s.exec(shot);
  if(!match)throw Error('未收到设备截图');
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),'zxb-frame-'));
  try {
    const file=path.join(dir,'frame.'+match[1]);
    await fs.writeFile(file,Buffer.from(match[2],'base64'),{mode:0o600});
    const {stdout}=await execFile(path.join(__dirname,'ocr'),[file],{timeout});
    return JSON.parse(stdout);
  } finally {
    await fs.rm(dir,{force:true,recursive:true});
  }
}

module.exports={readText};
