import unittest
from src import local_question_generation
from tests import local_generation_cases as cases

class ShiftLocalTests(cases.GenerationCases):
    module=local_question_generation
    version='shift1'

if __name__=='__main__':unittest.main()
