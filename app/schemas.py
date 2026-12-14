from pydantic import BaseModel

class MatchCreate(BaseModel):
    date: str
    score_text: str
