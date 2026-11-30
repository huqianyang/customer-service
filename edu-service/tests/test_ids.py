"""运行时取号（``next_sequence_id``）测试：SPEC-03 §1.3 "最大序号 + 1"。"""

from edu_service.common.ids import next_sequence_id
from edu_service.models import RefundRequest, ServiceTicket
from tests.test_models import make_chain, make_refund


def test_next_id_follows_seed_data(db):
    """种子里最大的退费单是 RF_0006、工单是 TK_0008，下一个分别是 RF_0007、TK_0009。"""
    assert next_sequence_id(db, RefundRequest, "RF") == "RF_0007"
    assert next_sequence_id(db, ServiceTicket, "TK") == "TK_0009"


def test_next_id_is_numeric_not_lexicographic(db):
    """按数字取最大，而不是按字符串：库里有 RF_9999 时下一个是 RF_10000；
    再有了 RF_10000，下一个必须是 RF_10001（字符串比较会认为 RF_9999 更大，取号就重复了）。"""
    item, _ = make_chain(db)
    db.add(make_refund(item, "RF_9999", "rejected"))
    db.flush()
    assert next_sequence_id(db, RefundRequest, "RF") == "RF_10000"
    db.add(make_refund(item, "RF_10000", "rejected"))
    db.flush()
    assert next_sequence_id(db, RefundRequest, "RF") == "RF_10001"
