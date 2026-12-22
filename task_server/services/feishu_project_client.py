"""Feishu Project OpenAPI. Group bot webhooks use different credentials and receipts."""
import http.client
import json
import os
import re

from task_server.core.http_client import read_response_bytes, ResponseTooLargeError


class ProjectUnavailable(RuntimeError):
    pass


class ProjectRejected(RuntimeError):
    pass


CREDENTIALS = ('FEISHU_PROJECT_PLUGIN_ID', 'FEISHU_PROJECT_PLUGIN_SECRET', 'FEISHU_PROJECT_USER_KEY')


def missing_credentials():
    return [key for key in CREDENTIALS if not os.getenv(key, '').strip()]


def _post(path, payload, headers=None, *, read_page=None, method="POST"):
    if not re.fullmatch(r'/open_api/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+', path):
        raise ValueError('feishu_project_path_invalid')
    connection = http.client.HTTPSConnection('project.feishu.cn', timeout=12)
    try:
        if read_page is not None:
            if not path.endswith('/comments') or type(read_page) is not int or read_page < 1:
                raise ValueError('invalid_comment_page')
            path += '?page_size=100&page_num=' + str(read_page)
        connection.request('GET' if read_page else method, path,
                           None if read_page else json.dumps(payload, ensure_ascii=False).encode(),
                           {'Content-Type': 'application/json', **(headers or {})})
        reply = connection.getresponse()
        if not 200 <= reply.status < 300:
            detail = 'feishu_http_' + str(reply.status)
            try:
                error = json.loads(read_response_bytes(reply, 32 * 1024, '飞书项目'))
            except (ValueError, OSError, http.client.HTTPException, ResponseTooLargeError):
                error = None
            code = error.get('err_code') if isinstance(error, dict) else None
            # Feishu explicitly guarantees no work item was created for missing required fields.
            if reply.status == 400 and type(code) is int and code == 20038 and path.endswith('/work_item/create'):
                error_info = error.get('err')
                msg = error_info.get('msg') if isinstance(error_info, dict) else None
                field = re.search(r'\(([a-zA-Z_][a-zA-Z0-9_]{0,63})\) required\Z', msg) if isinstance(msg, str) else None
                detail = 'feishu_business_error_20038'
                if field:
                    detail += '_field_' + field.group(1)
                raise ProjectRejected(detail)
            if type(code) is int and 0 < abs(code) < 10**10:
                detail += '_business_' + str(code)
            raise ProjectUnavailable(detail)
        value = json.loads(read_response_bytes(reply, 4 * 1024 * 1024, '飞书项目'))
        if not isinstance(value, dict):
            raise ProjectUnavailable('feishu_invalid_receipt')
        return value
    except (OSError, http.client.HTTPException, ValueError, ResponseTooLargeError) as exc:
        raise ProjectUnavailable('feishu_response_unavailable') from None
    finally:
        connection.close()


def project_headers():
    if missing_credentials():
        raise ProjectUnavailable('feishu_credentials_missing')
    reply = _post('/open_api/authen/plugin_token', {'plugin_id':os.environ[CREDENTIALS[0]],
                  'plugin_secret':os.environ[CREDENTIALS[1]], 'type':0})
    error, data = reply.get('error'), reply.get('data')
    if not isinstance(error, dict) or type(error.get('code')) is not int or error['code'] != 0:
        raise ProjectUnavailable('feishu_plugin_auth_failed')
    token = data.get('token') if isinstance(data, dict) else None
    if not isinstance(token, str) or not token.strip():
        raise ProjectUnavailable('feishu_plugin_auth_failed')
    return {'X-PLUGIN-TOKEN':token, 'X-USER-KEY':os.environ[CREDENTIALS[2]]}


def project_post(path, payload, *, headers=None):
    result = _post(path, payload, headers or project_headers())
    code = result.get('err_code')
    if type(code) is not int:
        raise ProjectUnavailable('feishu_invalid_receipt')
    if code != 0:
        raise ProjectRejected('feishu_business_error_' + str(code))
    return result

def project_put_node(path, payload, *, headers):
    if not re.fullmatch(r'/open_api/[A-Za-z0-9_-]+/workflow/story/[0-9]+/node/[A-Za-z0-9_-]+',path):
        raise ValueError('invalid_node_path')
    result = _post(path, payload, headers, method='PUT')
    if type(result.get('err_code')) is not int or result['err_code'] != 0:
        raise ProjectRejected('feishu_schedule_update_rejected')
    return result



def project_put_item(path, payload, *, headers):
    if not re.fullmatch(r"/open_api/[A-Za-z0-9_-]+/work_item/story/[0-9]+", path):
        raise ValueError("invalid_work_item_path")
    result = _post(path, payload, headers, method="PUT")
    if type(result.get("err_code")) is not int or result["err_code"] != 0:
        raise ProjectRejected("feishu_work_item_update_rejected")
    return result


def find_comment(path, issue, text, headers):
    for page in range(1,101):
        result = _post(path+'/comments', None, headers, read_page=page)
        rows = result.get('data')
        if result.get('err_code') != 0 or not isinstance(rows,list):
            raise ProjectUnavailable('feishu_comment_list_invalid')
        for row in rows:
            if (row.get('work_item_id') == issue and row.get('content') == text
                    and type(row.get('id')) is int and row['id'] > 0):
                return row['id']
        if len(rows) < 100:
            return None
    raise ProjectUnavailable('feishu_comment_list_incomplete')
