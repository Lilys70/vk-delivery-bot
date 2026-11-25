"""Тесты хранилища заявок (хранилище/заявки.py).

Проект 5 не отправляет заявки в Битрикс24 — они пишутся в JSON.
Проверяем то, что важно для сохранности данных:

- заявка сохраняется со всеми полями и временем, включая оба города;
- вторая заявка дописывается, а не затирает первую;
- русский текст пишется в UTF-8 и читается обратно;
- заявка без расчёта (города, вес и стоимость None) не ломает файл;
- битый JSON не теряется: рядом появляется копия, работа идёт дальше;
- пустой файл и отсутствие файла дают пустой список, а не ошибку.

Все тесты работают во временной папке: настоящий хранилище/заявки.json
не трогается.
"""

import json
import logging
import tempfile
import unittest
from pathlib import Path

from хранилище.заявки import load_applications, save_application


class ApplicationStorageTestCase(unittest.TestCase):
    """Сохранение и чтение заявок в изолированной папке."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "заявки.json"
        # Warning про битый файл проверяется в самих тестах,
        # в выводе он не нужен.
        logging.disable(logging.CRITICAL)

    def tearDown(self):
        logging.disable(logging.NOTSET)
        self.temp_dir.cleanup()

    def test_saves_all_fields(self):
        """В заявке есть время, id, имя, телефон, оба города, вес и цена."""
        application = save_application(
            vk_id=123456,
            name="Иван",
            phone="+7 900 000-00-00",
            city="Москва",
            weight=12.5,
            cost=2250,
            origin="Санкт-Петербург",
            path=self.path,
        )

        self.assertEqual(application["vk_id"], 123456)
        self.assertEqual(application["name"], "Иван")
        self.assertEqual(application["origin"], "Санкт-Петербург")
        self.assertEqual(application["city"], "Москва")
        self.assertEqual(application["weight"], 12.5)
        self.assertEqual(application["cost"], 2250)
        self.assertTrue(application["timestamp"])

    def test_origin_defaults_to_none(self):
        """Старый вызов без города отправления не ломается: origin = None."""
        application = save_application(
            vk_id=1,
            name="Иван",
            phone="+7 900 000-00-08",
            city="Москва",
            weight=1,
            cost=1100,
            path=self.path,
        )

        self.assertIsNone(application["origin"])

    def test_second_application_is_appended(self):
        """Вторая заявка дописывается в конец файла."""
        save_application(1, "Иван", "+7 900 000-00-01", "Москва", 1, 1100,
                         path=self.path)
        save_application(2, "Анна", "+7 900 000-00-02", "Новосибирск", 2,
                         900, path=self.path)

        applications = load_applications(self.path)
        self.assertEqual(len(applications), 2)
        self.assertEqual(applications[0]["name"], "Иван")
        self.assertEqual(applications[1]["name"], "Анна")

    def test_cyrillic_is_saved_readable(self):
        """Русский текст на диске читается без ошибок кодировки."""
        save_application(1, "Ёлкина Евгения", "+7 900 000-00-03",
                         "Санкт-Петербург", 3.5, 1250, path=self.path)

        raw = self.path.read_text(encoding="utf-8")
        self.assertIn("Ёлкина Евгения", raw)
        self.assertIn("Санкт-Петербург", raw)

    def test_application_without_calculation(self):
        """Заявка без расчёта сохраняется с None вместо данных."""
        application = save_application(
            vk_id=1,
            name="Иван",
            phone="+7 900 000-00-04",
            city=None,
            weight=None,
            cost=None,
            path=self.path,
        )

        self.assertIsNone(application["origin"])
        self.assertIsNone(application["city"])
        self.assertIsNone(application["weight"])
        self.assertIsNone(application["cost"])
        self.assertEqual(len(load_applications(self.path)), 1)

    def test_missing_file_gives_empty_list(self):
        """Файла ещё нет — заявок нет, ошибки нет."""
        self.assertEqual(load_applications(self.path), [])

    def test_broken_json_is_backed_up(self):
        """Битый JSON: рядом появляется копия, чтение даёт пустой список."""
        self.path.write_text("{это не JSON", encoding="utf-8")

        self.assertEqual(load_applications(self.path), [])

        backups = list(self.path.parent.glob("заявки.битые.*.json"))
        self.assertEqual(len(backups), 1)
        self.assertIn("не JSON", backups[0].read_text(encoding="utf-8"))

    def test_not_a_list_is_backed_up(self):
        """В файле объект вместо списка — тоже считается поломкой."""
        self.path.write_text('{"заявка": 1}', encoding="utf-8")

        self.assertEqual(load_applications(self.path), [])
        self.assertEqual(
            len(list(self.path.parent.glob("заявки.битые.*.json"))), 1
        )

    def test_save_after_broken_file_starts_clean(self):
        """После поломки новая заявка пишется в чистый список."""
        self.path.write_text("сломано", encoding="utf-8")

        save_application(1, "Иван", "+7 900 000-00-05", "Москва", 1, 1100,
                         path=self.path)

        applications = load_applications(self.path)
        self.assertEqual(len(applications), 1)
        self.assertEqual(applications[0]["name"], "Иван")

    def test_file_is_valid_json_with_indent(self):
        """Файл можно открыть и прочитать json-модулем."""
        save_application(1, "Иван", "+7 900 000-00-06", "Москва", 1, 1100,
                         path=self.path)

        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertIsInstance(data, list)
        self.assertEqual(data[0]["phone"], "+7 900 000-00-06")

    def test_temp_file_is_removed(self):
        """После записи временный файл не остаётся в папке."""
        save_application(1, "Иван", "+7 900 000-00-07", "Москва", 1, 1100,
                         path=self.path)

        self.assertFalse(
            self.path.with_name(self.path.name + ".tmp").exists()
        )


if __name__ == "__main__":
    unittest.main()
