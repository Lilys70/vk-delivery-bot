"""Тесты замка одного запущенного экземпляра бота.

ВКонтакте доставляет сообщение каждому подключённому Long Poll
клиенту: два запущенных bot.py дают два одинаковых ответа и два
расходящихся состояния диалога. Замок держит локальный порт.
"""

import unittest

from bot import take_instance_lock


class InstanceLockTest(unittest.TestCase):
    """Первый экземпляр занимает порт, второй не запускается."""

    def setUp(self) -> None:
        self.first = take_instance_lock(0)
        self.assertIsNotNone(self.first)
        self.port = self.first.getsockname()[1]

    def tearDown(self) -> None:
        self.first.close()

    def test_second_instance_is_blocked(self) -> None:
        self.assertIsNone(take_instance_lock(self.port))

    def test_lock_frees_after_stop(self) -> None:
        self.first.close()
        second = take_instance_lock(self.port)
        self.assertIsNotNone(second)
        second.close()


if __name__ == "__main__":
    unittest.main()
