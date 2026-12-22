from task_server.services import feishu_development_design as dev

def test_material_id_codes_for_long_prd():
    for i in (1, 12, 60, 61, 74, 86, 96, 97, 100, 132):
        code = 'prd_inventory_invalid_v' + str(i)
        assert dev.design_failure_code(code) == code
    for other in ('0','00','01','133','150','9999','09','-1','60\n','１２'):
        assert not dev.design_failure_code('prd_inventory_invalid_v' + other)
