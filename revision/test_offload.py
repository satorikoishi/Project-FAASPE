import pytest

from offload_study import trace,expected,value,key,check_push
from offload_control import Control


def test_controls():
    c = Control(32,5000,0)
    c.record(4_999_999,9000)
    assert c.limit==16 and c.x==100 and not c.events
    c.record(5_000_000,9000)
    assert c.limit==8 and c.x==100
    c.record(50_000_000,9000)
    assert c.limit==4 and 0<c.x<100
    for i in range(1,200):
        c.record(50_000_000+i*100_000_000,1 if i%2 else 30000)
        assert 1<=c.limit<=32 and 0<=c.x<=100
    one = Control(1,200,0)
    one.record(6_000_000,1)
    assert one.limit==1


def test_pushback_boundary():
    check_push([2,900,16,16,20,19],1000,100,4)
    for invalid in ([2,899,16,16,20,19],[2,900,15,16,20,19],[2,900,16,15,20,19],
                    [2,900,16,16,20,20],[4,9000,16,16,20,19]):
        with pytest.raises(ValueError):
            check_push(invalid,1000,100,4)


def test_workloads():
    assert trace("cpu",900,20)==trace("cpu",900,20)
    assert trace("cpu",900,20)!=trace("cpu",902,20)
    assert value(63)[:9]==key(0) and len(value(0))==100
    assert expected(63,2,0)==(key(1),841^1)
