from collections import OrderedDict
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

import numpy as np
from runtime import Runtime


class WindowBudgetTest(TestCase):
    def test_cached_scores_keep_the_same_order_and_budget(self):
        engine = Runtime.__new__(Runtime)
        engine.seconds = 5
        engine.rerank_scores = OrderedDict()
        engine.require = Mock()
        engine.identity = Mock(return_value={"artifact_id": "fixture-a"})
        engine.normalize = str
        engine.tokenizer = Mock(return_value=SimpleNamespace(
            encode=lambda text, **kw: SimpleNamespace(ids=list(text), offsets=[(i, i + 1) for i in range(len(text))])))
        engine.run = Mock(side_effect=lambda role, pairs, deadline: (np.array([[len(pairs[0][1])]]), None))
        def search():
            return engine.rerank("q", ["short", "longer", "third"], 3, "fixture-a", window_budget=2)
        first = search()
        self.assertEqual([row["index"] for row in first["results"]], [1, 0])
        self.assertEqual(first["windows_executed"], 2)
        self.assertEqual(search(), first)
        self.assertEqual(engine.run.call_count, 2)
        engine.identity.return_value = {"artifact_id": "fixture-b"}
        search()
        self.assertEqual(engine.run.call_count, 4)
