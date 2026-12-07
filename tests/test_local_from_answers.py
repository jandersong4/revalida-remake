import unittest
from src import local_from_answers
from tests import local_generation_cases as cases

class FromAnswersLocalTests(cases.GenerationCases):
    module=local_from_answers
    version='from_answers'

if __name__=='__main__':unittest.main()
