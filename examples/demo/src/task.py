from pydantic import BaseModel
class User(BaseModel):
    n: int
def repair(x):
    return x.model_fields['n'].type_
