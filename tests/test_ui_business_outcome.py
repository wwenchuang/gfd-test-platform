import pytest
from task_server.services import ui_business_outcome as outcomes


@pytest.mark.parametrize('data',[
    {'status':'blocked'},
    {'status':'failed','block_code':'fixture_preflight'},
    {'status':'passed','result':{'business_executed':False}},
    {'result':{'stderr':'环境预检阻塞：iPhone 前台应用不匹配。业务冒烟未执行。'}},
    {'result':{'stderr':'覆盖安装阻塞：包不存在。业务冒烟未执行。'}},
])
def test_preflight_reasons(data):
    assert outcomes.is_preflight_blocked(data)


@pytest.mark.parametrize('data',[{'status':'failed','result':{'stderr':'登录断言失败'}},
    {'status':'passed','result':{'business_executed':True}},
    {'status':'failed','result':{'stderr':'Assertion failed: 环境预检阻塞：提示。业务冒烟未执行。'}},
    {'status':'cancelled'},{'status':'queued'},{'status':'running'}])
def test_unrelated_status_is_not_an_environment_block(data):
    assert not outcomes.is_preflight_blocked(data)
