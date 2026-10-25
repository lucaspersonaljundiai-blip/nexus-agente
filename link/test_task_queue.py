import unittest
from task_queue import Task, eligible, dry_run

class QueueTests(unittest.TestCase):
    def test_priority_and_stable_order(self):
        tasks = [Task(9,'later','P2'), Task(4,'urgent','P0'), Task(3,'first','P0')]
        self.assertEqual([x.issue for x in eligible(tasks,set(),set())],[3,4,9])

    def test_dependencies_and_capabilities(self):
        tasks = [Task(1,'calendar','P0',dependencies=(10,),capabilities=('calendar',))]
        self.assertEqual(eligible(tasks,set(),{'calendar'}),[])
        self.assertEqual(eligible(tasks,{10},set()),[])
        self.assertEqual(len(eligible(tasks,{10},{'calendar'})),1)

    def test_blocked_and_dry_run(self):
        tasks = [Task(1,'blocked','P0',state='blocked'),Task(2,'ready','P1')]
        self.assertEqual(dry_run(tasks,set(),set()),[{'issue':2,'priority':'P1','title':'ready'}])

if __name__ == '__main__':
    unittest.main()
