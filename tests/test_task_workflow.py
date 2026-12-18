import unittest

from src.task_workflow import (make_task, edit_task, set_step_done,
                               set_task_done, task_context)


class TaskWorkflowTests(unittest.TestCase):
    def test_approved_steps_progress_edit_and_context(self):
        task = make_task({
            "title": "Research market size and competitors",
            "priority": "medium", "deadline": None,
            "steps": ["Identify customers", "Estimate market", "Compare competitors"],
        }, "Plan my research")
        self.assertEqual([step["title"] for step in task["steps"]],
                         ["Identify customers", "Estimate market", "Compare competitors"])
        original_id = task["id"]
        first_step_id = task["steps"][0]["id"]
        set_step_done(task, first_step_id, True)
        self.assertFalse(task["done"])
        self.assertEqual(sum(step["done"] for step in task["steps"]), 1)
        edit_task(task, {"title": "Research competitors", "priority": "high",
                         "deadline": "2026-12-20",
                         "steps": ["Identify customers", "Compare pricing"]})
        self.assertEqual(task["id"], original_id)
        self.assertEqual(task["steps"][0]["id"], first_step_id)
        self.assertTrue(task["steps"][0]["done"])
        self.assertFalse(task["steps"][1]["done"])
        self.assertIn("Research competitors", task_context(task))
        self.assertIn("Priority: high", task_context(task))
        self.assertIn("[x] Identify customers", task_context(task))
        set_step_done(task, task["steps"][1]["id"], True)
        self.assertTrue(task["done"])
        set_step_done(task, first_step_id, False)
        self.assertFalse(task["done"])
        set_task_done(task, True)
        self.assertTrue(all(step["done"] for step in task["steps"]))

    def test_reopening_preserves_completed_steps_until_manually_unchecked(self):
        task = make_task({"title": "Plan launch", "priority": "medium",
                          "deadline": None, "steps": ["Draft", "Review"]})
        set_task_done(task, True)
        set_task_done(task, False)
        self.assertFalse(task["done"])
        self.assertEqual([step["done"] for step in task["steps"]], [True, True])
        set_step_done(task, task["steps"][0]["id"], False)
        self.assertEqual([step["done"] for step in task["steps"]], [False, True])
        self.assertFalse(task["done"])

    def test_metadata_only_edits_preserve_reopened_task_and_completed_steps(self):
        draft = {"title": "Report", "priority": "medium", "deadline": "2027-01-01",
                 "steps": ["Draft", "Review", "Publish"]}
        for field, value in (("title", "New report"), ("priority", "high"),
                             ("deadline", "2028-02-29")):
            with self.subTest(field=field):
                task = make_task(draft)
                original_ids = [s["id"] for s in task["steps"]]
                set_task_done(task, True)
                set_task_done(task, False)
                edit_task(task, {**draft, field: value})
                self.assertEqual(task[field], value)
                self.assertFalse(task["done"])
                self.assertEqual([s["id"] for s in task["steps"]], original_ids)
                self.assertEqual([s["done"] for s in task["steps"]], [True, True, True])

    def test_reordering_does_not_recomplete_and_adding_a_step_reopens(self):
        task = make_task({"title": "Plan", "steps": ["A", "B"]})
        set_task_done(task, True)
        set_task_done(task, False)
        edit_task(task, {"title": "Plan", "steps": ["B", "A"]})
        self.assertFalse(task["done"])
        set_task_done(task, True)
        edit_task(task, {"title": "Plan", "steps": ["B", "A", "C"]})
        self.assertFalse(task["done"])
        self.assertEqual([s["done"] for s in task["steps"]], [True, True, False])

    def test_duplicate_text_edit_does_not_guess_which_completed_step_survived(self):
        task = make_task({"title": "Plan", "steps": ["Read", "Read"]})
        set_step_done(task, task["steps"][0]["id"], True)
        ids = [step["id"] for step in task["steps"]]
        edit_task(task, {"priority": "high"})
        self.assertEqual(task["priority"], "high")
        with self.assertRaises(ValueError):
            edit_task(task, {"title": "Changed", "steps": ["Read"]})
        self.assertEqual(task["title"], "Plan")
        self.assertEqual([s["id"] for s in task["steps"]], ids)
        self.assertEqual([s["done"] for s in task["steps"]], [True, False])


if __name__ == "__main__":
    unittest.main()
