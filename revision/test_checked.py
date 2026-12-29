import pytest
from checked import (inputs, registration, expected, repeated, chain, graph, copy, update,
                     rule, SIMPLE, GRAPH, COST, HIGH, variants, K_ONLY)
from checked_report import savings


def test_registration():
    def predicate(client):
        if client.get("x")[2]:
            return client.get("y")
    assert registration(predicate)["rpn"] is None
    assert registration(repeated)["rpn"]=="1 depth *"
    assert registration(chain)["rpn"]=="1 depth *"
    assert registration(copy)["rpn"]=="1 1 +"
    assert registration(graph)["rpn"] is None


def test_outputs():
    data = {"graph-a":"b c","graph-b":"c","graph-c":""}
    assert expected(graph,"graph-a",2,data)==(update(update(update(0,"b c"),"c"),""),3,0)
    assert expected(copy,"source",8,{"source":"xyz"})==(update(0,"xyz"),1,1)


def test_blind():
    frozen = {"d":5,"floors":{1:1025}}
    assert rule(COST,1,1,frozen)=="route 1025 0"
    assert rule(GRAPH,None,2,frozen)=="route 131072 5"
    assert rule(SIMPLE,3,3,frozen)=="route 131072 0"
    assert rule("Hit+Depth4+Size",4,4,frozen)=="route 0 0"
    assert rule("Hit+Depth6+Size",4,4,frozen)=="route 131072 0"
    assert K_ONLY in variants("graph","long") and K_ONLY not in variants("mixed","long")
    _,data,trace,hot = inputs("switch",120,12)
    assert len(hot)==60 and len(data)==120
    assert inputs("mixed",80,5)==inputs("mixed",80,5)
    assert inputs("mixed",80,5)!=inputs("mixed",80,6)


def test_sign():
    values = [dict(case="x",variant=v,rep=0,client_sum=t,client_p95=t,controller_sum=t,wall_us=t)
              for v,t in (("a",100),("b",80))]
    _,rows = savings(values)
    r = next(item for item in rows if item["variant"]=="b")
    assert r["wins"]==1 and r["client_sum"]==pytest.approx(20)
