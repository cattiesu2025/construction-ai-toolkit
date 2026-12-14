"""Single source of "today" for business logic.

Set AS_OF_DATE=YYYY-MM-DD to evaluate the data as of a fixed day — evals pin
it so delay figures (which grow every day) match what the test cases were
labelled against.
"""
import os
from datetime import date


def today() -> date:
    value = os.getenv("AS_OF_DATE")
    return date.fromisoformat(value) if value else date.today()
