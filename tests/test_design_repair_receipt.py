from task_server.services.requirement_version_case_design import _repair_summary

def test_repair_decisions_no_raw_content():
    rows=[dict(accepted=True,request_id='private',reason='private'),
          dict(accepted=False,audit_completed=False,resolved=None,introduced=None),
          dict(accepted=False,audit_completed=True,resolved=2,introduced=1),
          dict(accepted=True,audit_completed=True,resolved=3,introduced=0),
          dict(accepted="yes"), None]
    assert _repair_summary(dict(evidence=dict(repairs=rows))) == [
        {'accepted':False,'completed':False},
        {'accepted':False,'completed':True,'resolved':2,'introduced':1},
        {'accepted':True,'completed':True,'resolved':3,'introduced':0}]
    assert _repair_summary({}) == []
