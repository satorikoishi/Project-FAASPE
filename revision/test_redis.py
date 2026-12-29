import io
import pytest
from redis_study import frame, key, reply, checked

def test_protocol():
    assert frame(b"GET",b"x")==b"*2\r\n$3\r\nGET\r\n$1\r\nx\r\n"
    assert reply(io.BytesIO(b"$3\r\na\r\n\r\n"))==b"a\r\n"
    assert reply(io.BytesIO(b"+OK\r\n"))==b"OK"
    assert key(1008)==key(8)
    with pytest.raises(ValueError):
        checked(b"1",b"2")

@pytest.mark.parametrize("line",[b"",b"-ERR\r\n",b"$-1\r\n",b"$3\r\na"])
def test_bad(line):
    with pytest.raises(IOError):
        reply(io.BytesIO(line))
