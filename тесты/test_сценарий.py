"""Тесты сценария целиком: от «Начать» до заявки в JSON.

ВКонтакте здесь не нужен: обработчики вызываются напрямую с заглушкой
сообщения. Проверяем то, что видит пользователь и что попадает в файл:

- «Начать» показывает приветствие и меню;
- расчёт: город отправления кнопкой, город назначения кнопкой, вес
  текстом, результат 2250 руб. для Москва → Москва;
- смена города отправления меняет стоимость того же маршрута;
- кнопка назначения без отправления возвращает к вопросу «Откуда везём»;
- ошибка веса оставляет шаг открытым, следующий ввод срабатывает;
- заявка после расчёта сохраняет оба города, вес и стоимость;
- заявка сразу из меню сохраняет вместо расчёта None;
- команда /start на шаге заявки сбрасывает диалог;
- после заявки состояние пустое: следующий диалог начинается с нуля.

Запись идёт во временный файл: настоящий хранилище/заявки.json
не трогается.
"""

import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bot
from хранилище import заявки as storage

PEER_ID = 1001


def keyboard_labels(keyboard):
    """Подписи кнопок из JSON-клавиатуры, которую отдал бот."""
    return [
        button["action"]["label"]
        for row in json.loads(keyboard)["buttons"]
        for button in row
    ]


def keyboard_payloads(keyboard):
    """Payload кнопок из JSON-клавиатуры: строкой в JSON, словарём тут."""
    payloads = []
    for row in json.loads(keyboard)["buttons"]:
        for button in row:
            raw = button["action"].get("payload") or "{}"
            payloads.append(json.loads(raw) if isinstance(raw, str) else raw)
    return payloads


class FakeMessage:
    """Сообщение ВКонтакте, у которого запоминаются ответы бота."""

    def __init__(self, text="", payload=None, peer_id=PEER_ID, from_id=7):
        self.text = text
        self.peer_id = peer_id
        self.from_id = from_id
        self.answers = []
        self._payload = payload

    async def answer(self, text, keyboard=None):
        self.answers.append({"text": text, "keyboard": keyboard})

    def get_payload_json(self):
        return self._payload

    @property
    def last_text(self):
        return self.answers[-1]["text"]


class ScenarioTestCase(unittest.IsolatedAsyncioTestCase):
    """Полный путь пользователя по сценарию бота."""

    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "заявки.json"
        self.patcher = mock.patch.object(
            bot,
            "save_application",
            side_effect=self._save_to_temp,
        )
        self.patcher.start()
        await bot.STATE_DISPENSER.delete(PEER_ID)
        # Ожидаемые warning и traceback (битый файл, ошибка записи)
        # в выводе тестов не нужны.
        logging.disable(logging.CRITICAL)

    async def asyncTearDown(self):
        logging.disable(logging.NOTSET)
        self.patcher.stop()
        await bot.STATE_DISPENSER.delete(PEER_ID)
        self.temp_dir.cleanup()

    def _save_to_temp(self, **kwargs):
        """Подменяет хранилище: заявка пишется во временную папку."""
        return storage.save_application(path=self.path, **kwargs)

    async def start(self):
        message = FakeMessage(text="/start")
        await bot.on_start(message)
        return message

    async def calculate(
        self,
        weight_text="12,5",
        origin="Москва",
        destination="Москва",
    ):
        """Проходит расчёт до экрана результата.

        По умолчанию маршрут Москва → Москва: 500 + 1250 + 500 = 2250.
        Другие города передаются аргументами.
        """
        await bot.on_calc_start(FakeMessage(payload={"cmd": "calc"}))
        origin_choice = FakeMessage(
            payload={"cmd": "origin", "city": origin}
        )
        await bot.on_origin(origin_choice)
        city = FakeMessage(payload={"cmd": "city", "city": destination})
        await bot.on_city(city)
        result = FakeMessage(text=weight_text)
        await bot.on_weight(result)
        return result

    async def test_start_shows_greeting_and_menu(self):
        message = await self.start()

        self.assertIn("Калькулятор доставки", message.last_text)
        labels = keyboard_labels(message.answers[-1]["keyboard"])
        self.assertIn("Поехали", labels)
        self.assertIn("Оформить заявку", labels)
        self.assertIsNone(await bot.STATE_DISPENSER.get(PEER_ID))

    async def test_ask_origin_and_city_show_city_buttons(self):
        """Сначала «Откуда везём?», потом «Куда везём?» — с городами."""
        message = FakeMessage(payload={"cmd": "calc"})
        await bot.on_calc_start(message)

        self.assertIn("Откуда везём", message.last_text)
        self.assertIn("Выберите город", message.last_text)
        labels = keyboard_labels(message.answers[-1]["keyboard"])
        for city in bot.CITIES:
            self.assertIn(city, labels)
        payloads = keyboard_payloads(message.answers[-1]["keyboard"])
        self.assertTrue(all(item["cmd"] == "origin" for item in payloads))
        peer = await bot.STATE_DISPENSER.get(PEER_ID)
        self.assertTrue(peer.state.endswith("waiting_origin"))

        city_step = FakeMessage(payload={"cmd": "origin", "city": "Москва"})
        await bot.on_origin(city_step)

        self.assertIn("Куда везём", city_step.last_text)
        labels = keyboard_labels(city_step.answers[-1]["keyboard"])
        for city in bot.CITIES:
            self.assertIn(city, labels)
        payloads = keyboard_payloads(city_step.answers[-1]["keyboard"])
        self.assertTrue(all(item["cmd"] == "city" for item in payloads))
        peer = await bot.STATE_DISPENSER.get(PEER_ID)
        self.assertTrue(peer.state.endswith("waiting_city"))

    def test_messages_send_response_model_is_ready(self):
        """Модель ответа messages.send собрана: иначе ответы бота падают."""
        from vkbottle_types.responses import messages as responses

        self.assertTrue(
            responses.MessagesSendPeerIdsResponse.__pydantic_complete__
        )

    async def test_calculation_result(self):
        message = await self.calculate()

        self.assertIn("Москва", message.last_text)
        self.assertIn("12.5", message.last_text)
        self.assertIn("2250", message.last_text)
        self.assertIsNotNone(message.answers[-1]["keyboard"])

    async def test_different_origin_changes_result(self):
        """Новосибирск → Санкт-Петербург дороже Москвы → СПб на 100 руб."""
        from_moscow = await self.calculate(
            origin="Москва",
            destination="Санкт-Петербург",
        )
        self.assertIn("2050", from_moscow.last_text)
        self.assertIn("Москва → Санкт-Петербург", from_moscow.last_text)

        await bot.STATE_DISPENSER.delete(PEER_ID)
        from_novosibirsk = await self.calculate(
            origin="Новосибирск",
            destination="Санкт-Петербург",
        )
        self.assertIn("2150", from_novosibirsk.last_text)
        self.assertIn(
            "Новосибирск → Санкт-Петербург",
            from_novosibirsk.last_text,
        )

    async def test_city_without_origin_restarts_calculation(self):
        """Кнопка назначения без отправления возвращает к «Откуда везём»."""
        await bot.on_calc_start(FakeMessage(payload={"cmd": "calc"}))
        city = FakeMessage(payload={"cmd": "city", "city": "Москва"})
        await bot.on_city(city)

        self.assertIn("город отправления", city.last_text)
        labels = keyboard_labels(city.answers[-1]["keyboard"])
        self.assertIn("Москва", labels)
        peer = await bot.STATE_DISPENSER.get(PEER_ID)
        self.assertTrue(peer.state.endswith("waiting_origin"))

    async def test_weight_error_keeps_step_open(self):
        await bot.on_calc_start(FakeMessage(payload={"cmd": "calc"}))
        await bot.on_origin(
            FakeMessage(payload={"cmd": "origin", "city": "Москва"})
        )
        city = FakeMessage(payload={"cmd": "city", "city": "Москва"})
        await bot.on_city(city)

        wrong = FakeMessage(text="два килограмма")
        await bot.on_weight(wrong)
        self.assertIn("Вес не поняла", wrong.last_text)

        peer = await bot.STATE_DISPENSER.get(PEER_ID)
        self.assertTrue(peer.state.endswith("waiting_weight"))

        right = FakeMessage(text="3")
        await bot.on_weight(right)
        self.assertIn("1300", right.last_text)

    async def test_order_after_calculation_saves_city_and_cost(self):
        await self.start()
        await self.calculate()

        ask_name = FakeMessage(payload={"cmd": "order"})
        await bot.on_order_start(ask_name)
        self.assertIn("Как вас зовут", ask_name.last_text)

        name = FakeMessage(text="Иван")
        await bot.on_order_name(name)
        self.assertIn("телефон", name.last_text)

        phone = FakeMessage(text="+7 900 000-00-00")
        await bot.on_order_phone(phone)
        self.assertEqual(
            phone.last_text,
            "Спасибо, Иван! Мы свяжемся с вами.",
        )

        applications = storage.load_applications(self.path)
        self.assertEqual(len(applications), 1)
        self.assertEqual(applications[0]["vk_id"], 7)
        self.assertEqual(applications[0]["name"], "Иван")
        self.assertEqual(applications[0]["origin"], "Москва")
        self.assertEqual(applications[0]["city"], "Москва")
        self.assertEqual(applications[0]["weight"], 12.5)
        self.assertEqual(applications[0]["cost"], 2250)
        self.assertIsNone(await bot.STATE_DISPENSER.get(PEER_ID))

    async def test_order_without_calculation_saves_none(self):
        await self.start()
        await bot.on_order_start(FakeMessage(payload={"cmd": "order"}))
        await bot.on_order_name(FakeMessage(text="Анна"))
        phone = FakeMessage(text="+7 900 000-00-02")
        await bot.on_order_phone(phone)

        applications = storage.load_applications(self.path)
        self.assertEqual(applications[0]["name"], "Анна")
        self.assertIsNone(applications[0]["origin"])
        self.assertIsNone(applications[0]["city"])
        self.assertIsNone(applications[0]["weight"])
        self.assertIsNone(applications[0]["cost"])

    async def test_short_name_keeps_step_open(self):
        await bot.on_order_start(FakeMessage(payload={"cmd": "order"}))
        wrong = FakeMessage(text="И")
        await bot.on_order_name(wrong)
        self.assertIn("от 2 до 64", wrong.last_text)

        right = FakeMessage(text="Иван")
        await bot.on_order_name(right)
        self.assertIn("телефон", right.last_text)

    async def test_command_resets_order_form(self):
        await bot.on_order_start(FakeMessage(payload={"cmd": "order"}))

        message = FakeMessage(text="/start")
        await bot.on_order_name(message)

        self.assertIn("Калькулятор доставки", message.last_text)
        self.assertIsNone(await bot.STATE_DISPENSER.get(PEER_ID))
        self.assertEqual(storage.load_applications(self.path), [])

    async def test_unknown_text_shows_menu(self):
        message = FakeMessage(text="абракадабра")
        await bot.on_unknown(message)

        self.assertIn("Не поняла сообщение", message.last_text)
        labels = keyboard_labels(message.answers[-1]["keyboard"])
        self.assertIn("Рассчитать стоимость", labels)

    async def test_save_error_keeps_phone_step(self):
        await bot.on_order_start(FakeMessage(payload={"cmd": "order"}))
        await bot.on_order_name(FakeMessage(text="Иван"))

        with mock.patch.object(bot, "save_application", side_effect=OSError):
            message = FakeMessage(text="+7 900 000-00-03")
            await bot.on_order_phone(message)

        self.assertIn("Не удалось сохранить заявку", message.last_text)
        peer = await bot.STATE_DISPENSER.get(PEER_ID)
        self.assertTrue(peer.state.endswith("waiting_phone"))


if __name__ == "__main__":
    unittest.main()

