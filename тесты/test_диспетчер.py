"""Тесты через настоящий диспетчер vkbottle.

В `test_сценарий.py` обработчики вызываются напрямую, поэтому порядок
правил там не проверяется. Здесь сообщение идёт тем же путём, что
в ВКонтакте: событие Long Poll → правила → обработчик → состояние.

Так ловится перескок шагов: кнопка из старого сообщения или текст
кнопки, набранный руками, не должны перебивать текущий шаг формы.

ВКонтакте и сеть не нужны: событие собирается вручную, ответы бота
перехватываются. Заявки пишутся во временный файл.
"""

import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bot
from vkbottle.bot import Bot
from vkbottle.tools.mini_types.bot import MessageMin

from хранилище import заявки as storage

PEER_ID = 2000000007


def long_poll_event(text="", payload=None):
    """Событие message_new в том виде, в каком его присылает ВК."""
    message = {
        "date": 0,
        "from_id": PEER_ID - 2000000000,
        "id": 1,
        "out": 0,
        "peer_id": PEER_ID,
        "text": text,
        "conversation_message_id": 1,
        "version": 1,
        "fwd_messages": [],
        "attachments": [],
        "important": False,
        "is_hidden": False,
        "random_id": 0,
    }
    if payload is not None:
        message["payload"] = json.dumps(payload, ensure_ascii=False)
    return {
        "type": "message_new",
        "object": {"message": message, "client_info": {}},
        "group_id": 1,
    }


class DispatchTestCase(unittest.IsolatedAsyncioTestCase):
    """Шаги сценария через правила и диспетчер vkbottle."""

    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "заявки.json"
        self.patcher = mock.patch.object(
            bot,
            "save_application",
            side_effect=self._save_to_temp,
        )
        self.patcher.start()

        self.bot = Bot(token="test", state_dispenser=bot.STATE_DISPENSER)
        bot.register_handlers(self.bot)
        self.view = self.bot.labeler.message_view

        await bot.STATE_DISPENSER.delete(PEER_ID)
        logging.disable(logging.CRITICAL)

    async def asyncTearDown(self):
        logging.disable(logging.NOTSET)
        self.patcher.stop()
        await bot.STATE_DISPENSER.delete(PEER_ID)
        self.temp_dir.cleanup()

    def _save_to_temp(self, **kwargs):
        """Заявка уходит во временный файл, настоящий не трогается."""
        return storage.save_application(path=self.path, **kwargs)

    async def send(self, text="", payload=None):
        """Прогоняет событие через диспетчер и возвращает ответы бота."""
        answers = []

        async def fake_answer(message, text=None, keyboard=None, **kwargs):
            answers.append(text)

        with mock.patch.object(MessageMin, "answer", fake_answer):
            await self.view.handle_event(
                long_poll_event(text, payload),
                None,
                bot.STATE_DISPENSER,
            )
        return answers

    async def state(self):
        """Текущее состояние диалога строкой или None."""
        peer = await bot.STATE_DISPENSER.get(PEER_ID)
        return None if peer is None else str(peer.state)

    async def test_weight_after_city_shows_result(self):
        """Откуда → куда → вес: результат с суммой, а не вопрос."""
        await self.send("/start")
        await self.send("Поехали", {"cmd": "calc"})
        ask_city = await self.send(
            "Москва", {"cmd": "origin", "city": "Москва"}
        )
        self.assertIn("Куда везём", ask_city[-1])
        ask_weight = await self.send(
            "Москва", {"cmd": "city", "city": "Москва"}
        )
        self.assertIn("Какой вес у груза", ask_weight[-1])

        answers = await self.send("12,5")

        self.assertTrue(any("2250" in text for text in answers))
        self.assertFalse(any("телефон" in text.lower() for text in answers))
        self.assertEqual(
            await self.state(),
            bot.state_repr(bot.CalcStates.RESULT),
        )

    async def test_origin_button_asks_destination(self):
        """Кнопка отправления переводит на шаг «Куда везём?»."""
        await self.send("Поехали", {"cmd": "calc"})
        answers = await self.send(
            "Новосибирск", {"cmd": "origin", "city": "Новосибирск"}
        )

        self.assertIn("Куда везём", answers[-1])
        self.assertEqual(
            await self.state(),
            bot.state_repr(bot.CalcStates.WAITING_CITY),
        )

    async def test_city_button_without_origin_asks_origin(self):
        """Кнопка назначения из старого сообщения начинает с отправления."""
        await self.send("Поехали", {"cmd": "calc"})
        answers = await self.send(
            "Москва", {"cmd": "city", "city": "Москва"}
        )

        self.assertIn("город отправления", answers[-1])
        self.assertEqual(
            await self.state(),
            bot.state_repr(bot.CalcStates.WAITING_ORIGIN),
        )

    async def test_full_scenario_saves_application(self):
        """Весь путь: расчёт, заявка и запись в JSON с двумя городами."""
        await self.send("/start")
        await self.send("Поехали", {"cmd": "calc"})
        await self.send("Москва", {"cmd": "origin", "city": "Москва"})
        await self.send(
            "Санкт-Петербург",
            {"cmd": "city", "city": "Санкт-Петербург"},
        )
        await self.send("12,5")
        await self.send("Оформить заявку", {"cmd": "order"})
        await self.send("Иван")
        thanks = await self.send("+7 900 000-00-07")

        self.assertIn("Спасибо, Иван!", thanks[-1])
        applications = storage.load_applications(self.path)
        self.assertEqual(len(applications), 1)
        self.assertEqual(applications[0]["origin"], "Москва")
        self.assertEqual(applications[0]["city"], "Санкт-Петербург")
        self.assertEqual(applications[0]["weight"], 12.5)
        self.assertEqual(applications[0]["cost"], 2050)
        self.assertIsNone(await self.state())

    async def test_city_button_keeps_form_step(self):
        """Кнопка города на шаге телефона шаг не сбивает."""
        await self.send("Оформить заявку", {"cmd": "order"})
        await self.send("Иван")
        self.assertEqual(
            await self.state(),
            bot.state_repr(bot.OrderStates.WAITING_PHONE),
        )

        answers = await self.send(
            "Москва", {"cmd": "city", "city": "Москва"}
        )

        self.assertIn("Ваш телефон для связи", answers[-1])
        self.assertEqual(
            await self.state(),
            bot.state_repr(bot.OrderStates.WAITING_PHONE),
        )

    async def test_order_button_on_name_step_repeats_question(self):
        """Повторное «Оформить заявку» не сбрасывает введённое имя."""
        await self.send("Оформить заявку", {"cmd": "order"})
        answers = await self.send("Оформить заявку", {"cmd": "order"})

        self.assertIn("Как вас зовут", answers[-1])
        self.assertEqual(
            await self.state(),
            bot.state_repr(bot.OrderStates.WAITING_NAME),
        )

    async def test_button_text_is_not_saved_as_phone(self):
        """Подпись кнопки, набранная руками, телефоном не становится."""
        await self.send("Оформить заявку", {"cmd": "order"})
        await self.send("Иван")
        answers = await self.send("Рассчитать стоимость")

        self.assertIn("Телефон не сохранился", answers[-1])
        self.assertEqual(
            await self.state(),
            bot.state_repr(bot.OrderStates.WAITING_PHONE),
        )
        self.assertEqual(storage.load_applications(self.path), [])

    async def test_weight_text_is_not_saved_as_name(self):
        """Число на шаге имени именем не считается."""
        await self.send("Оформить заявку", {"cmd": "order"})
        answers = await self.send("12,5")

        self.assertIn("Имя должно быть", answers[-1])
        self.assertEqual(
            await self.state(),
            bot.state_repr(bot.OrderStates.WAITING_NAME),
        )


if __name__ == "__main__":
    unittest.main()


