from redis_mixed import inputs,register


def test_lookup():
    rpn,arb,lookup = register(100,200)
    assert rpn=="1 depth *" and not lookup[2] and lookup[3]
    for i in range(1,17):
        assert (arb.decide("walk",{"depth":i})=="func")==lookup[i]


def test_mixed_traces():
    left = inputs("uniform",42000)
    assert len(left)==600 and left==inputs("uniform",42000)
    assert left!=inputs("shallow",42000) and left!=inputs("uniform",42100)
    assert all(0<=i<1000 and 1<=d<=16 for i,d in left)
