from src.task import repair, User
def test_examples():
    assert repair(User(n=2)) == int
    assert repair(User(n=0)) == int
