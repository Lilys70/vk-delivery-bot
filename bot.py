"""VK-бот «Калькулятор доставки» на vkbottle.

Проект 5: сценарий повторяет Telegram-бота Проекта 3, но без
интеграции с Битрикс24 — заявки сохраняются в хранилище/заявки.json.

Сценарий:
    «Начать» → «Поехали» → город отправления кнопкой →
    город назначения кнопкой → вес текстом →
    результат по формуле → «Оформить заявку» → имя → телефон →
    заявка в JSON → «Спасибо! Мы свяжемся с вами.»

Запуск: python bot.py (из папки проекта, токен читается из .env).
Проверка без токена и без сети: python bot.py --check
"""

import asyncio
import json
import logging
import os
import socket
import sys
from pathlib import Path

from dotenv import load_dotenv
from vkbottle import (
    APIAuthError,
    BaseStateGroup,
    Keyboard,
    KeyboardButtonColor,
    Text,
    VKAPIError,
)
from vkbottle.bot import Bot, Message
from vkbottle.dispatch.dispenser import BuiltinStateDispenser
from vkbottle.dispatch.rules.base import (
    PayloadContainsRule,
    StateRule,
    TextRule,
)

from данные.cities import (
    CITIES,
    MAX_WEIGHT,
    MIN_WEIGHT,
    ORIGIN_RATES,
    calculate_cost,
)
from хранилище.заявки import save_application


def fix_response_models() -> None:
    """Достраивает модель ответа messages.send (баг vkbottle-types).

    В пакете vkbottle-types 5.199.99.22 модель ответа ссылается на
    MessagesSendUserIdsResponseItem, но не импортирует это имя в свой
    модуль. На pydantic 2.14 такая модель остаётся недостроенной, и
    каждый ответ бота падает с PydanticUserError уже после отправки
    сообщения: текст до человека доходит, а обработчик обрывается.
    Добавляем имя в модуль и пересобираем модели на месте.
    """

    try:
        import vkbottle_types.responses.messages as responses
        from vkbottle_types.objects import MessagesSendUserIdsResponseItem

        responses.MessagesSendUserIdsResponseItem = (
            MessagesSendUserIdsResponseItem
        )
        for model in (
            responses.MessagesSendUserIdsResponse,
            responses.MessagesSendPeerIdsResponse,
        ):
            model.model_rebuild(force=True)
    except (ImportError, AttributeError):
        # Другая версия пакета: модели уже собираются, лечить нечего.
        pass


fix_response_models()

# Пауза перед повтором, если ВКонтакте или сеть недоступны (секунды).
RETRY_DELAY = 15

# Локальный порт-замок: второй экземпляр бота не запустится.
# Порт выбран вне диапазона, который занимают редакторы и системные
# службы: 47821 уже слушал VS Code, и бот занимал адрес только за счёт
# особенности Windows с повторным bind. 41237 свободен.
INSTANCE_LOCK_PORT = 41237


def take_instance_lock(port: int = INSTANCE_LOCK_PORT) -> socket.socket | None:
    """Занимает локальный порт как замок одного запущенного бота.

    ВКонтакте доставляет каждое сообщение всем подключённым Long Poll
    клиентам. Если запустить bot.py дважды (в двух окнах, из venv и из
    системного Python), человек получает несколько одинаковых ответов,
    а состояния диалога расходятся: у каждого процесса своё.

    Возвращает открытый сокет, пока бот работает, или None, если порт
    уже занят другим экземпляром. Сокет закрывается вместе с процессом,
    поэтому «зависших» замков не остаётся.
    """
    locker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        locker.bind(("127.0.0.1", port))
    except OSError:
        locker.close()
        return None
    return locker


# Тексты, которыми открывается меню: кнопка ВКонтакте и команда.
START_TEXTS = ["/start", "начать", "start", "меню", "в меню"]

# --- Тексты сообщений --------------------------------------------------------

WELCOME_TEXT = (
    "Здравствуйте! Это бот «Калькулятор доставки».\n\n"
    "Считаю стоимость доставки по городам отправления и назначения "
    "и весу груза, а также принимаю заявки.\n\n"
    "Нажмите «Поехали», чтобы посчитать стоимость, "
    "или выберите «Оформить заявку»."
)

ASK_ORIGIN_TEXT = "Откуда везём груз? Выберите город отправления:"
ASK_CITY_TEXT = "Куда везём груз? Выберите город назначения:"
ASK_WEIGHT_TEXT = (
    "Какой вес у груза (в килограммах)? Напишите число, "
    "например: 12,5"
)
WEIGHT_ERROR_TEXT = (
    f"Вес не поняла: нужен груз от {MIN_WEIGHT} до {MAX_WEIGHT} кг. "
    "Напишите число, например: 12,5"
)
ORIGIN_LOST_TEXT = (
    "Не получилось определить город отправления. Начнём заново: "
    "выберите город кнопкой."
)
CITY_LOST_TEXT = (
    "Не получилось определить город назначения. Начнём заново: "
    "выберите город кнопкой."
)
RESULT_HINT_TEXT = (
    "Выберите действие кнопкой ниже или напишите «Начать», "
    "чтобы вернуться в меню."
)

ASK_NAME_TEXT = "Как вас зовут?"
NAME_ERROR_TEXT = (
    "Имя должно быть от 2 до 64 символов и содержать буквы. "
    "Напишите, пожалуйста, ещё раз."
)

ASK_PHONE_TEXT = "Ваш телефон для связи:"
PHONE_ERROR_TEXT = (
    "Телефон не сохранился: нужен номер из цифр, например "
    "+7 900 123-45-67. Напишите, пожалуйста, ещё раз."
)

THANKS_TEXT = "Спасибо, {name}! Мы свяжемся с вами."
SAVE_ERROR_TEXT = (
    "Не удалось сохранить заявку: что-то сломалось на нашей стороне. "
    "Отправьте телефон ещё раз или напишите позже."
)
UNKNOWN_TEXT = (
    "Не поняла сообщение. Нажмите «Рассчитать стоимость» "
    "или напишите «Начать», чтобы открыть меню."
)


def result_text(
    origin: str,
    destination: str,
    weight: float,
    cost: int,
) -> str:
    """Текст результата: откуда и куда везём, вес и итоговая сумма."""
    return (
        f"Стоимость доставки: {origin} → {destination}, "
        f"{weight:g} кг — {cost} руб."
    )


# --- Состояния ---------------------------------------------------------------
class CalcStates(BaseStateGroup):
    """Расчёт стоимости: откуда, куда, вес и экран результата."""

    WAITING_ORIGIN = "waiting_origin"
    WAITING_CITY = "waiting_city"
    WAITING_WEIGHT = "waiting_weight"
    RESULT = "result"


class OrderStates(BaseStateGroup):
    """Заявка на доставку: имя и телефон."""

    WAITING_NAME = "waiting_name"
    WAITING_PHONE = "waiting_phone"


# Состояния живут в памяти процесса: при перезапуске незаконченные
# диалоги сбрасываются, для учебного проекта этого достаточно.
STATE_DISPENSER = BuiltinStateDispenser()


# --- Клавиатуры --------------------------------------------------------------
def welcome_keyboard() -> str:
    """Кнопки под приветствием: старт расчёта и оформление заявки.

    «Поехали» отправляет payload cmd=calc — это тот же обработчик,
    что у «Рассчитать стоимость» в меню. Так сценарий запускается
    кнопкой из первого сообщения, без набора текста вручную.
    """
    keyboard = Keyboard(one_time=False)
    keyboard.add(
        Text("Поехали", payload={"cmd": "calc"}),
        color=KeyboardButtonColor.POSITIVE,
    )
    keyboard.row()
    keyboard.add(
        Text("Оформить заявку", payload={"cmd": "order"}),
        color=KeyboardButtonColor.SECONDARY,
    )
    return keyboard.get_json()


def menu_keyboard() -> str:
    """Главное меню: расчёт стоимости и заявка."""
    keyboard = Keyboard(one_time=False)
    keyboard.add(
        Text("Рассчитать стоимость", payload={"cmd": "calc"}),
        color=KeyboardButtonColor.PRIMARY,
    )
    keyboard.row()
    keyboard.add(
        Text("Оформить заявку", payload={"cmd": "order"}),
        color=KeyboardButtonColor.SECONDARY,
    )
    return keyboard.get_json()


def cities_keyboard(cmd: str = "city") -> str:
    """Кнопки городов: payload = {"cmd": <cmd>, "city": <название>}.

    cmd="origin" — шаг «Откуда везём?», cmd="city" — шаг «Куда везём?».
    По payload обработчик понимает, какой город выбрали: отправления
    или назначения.
    """
    keyboard = Keyboard(one_time=True)
    for index, city in enumerate(CITIES, start=1):
        keyboard.add(
            Text(city, payload={"cmd": cmd, "city": city}),
            color=KeyboardButtonColor.SECONDARY,
        )
        if index % 2 == 0:
            keyboard.row()
    return keyboard.get_json()


def result_keyboard() -> str:
    """Кнопки под результатом: оформить заявку или вернуться в меню."""
    keyboard = Keyboard(one_time=False)
    keyboard.add(
        Text("Оформить заявку", payload={"cmd": "order"}),
        color=KeyboardButtonColor.POSITIVE,
    )
    keyboard.row()
    keyboard.add(
        Text("В главное меню", payload={"cmd": "menu"}),
        color=KeyboardButtonColor.SECONDARY,
    )
    return keyboard.get_json()


# --- Вспомогательные функции -------------------------------------------------
def parse_weight(text: str) -> float | None:
    """Превращает текст в вес груза; None, если ввод не годится.

    Запятая принимается как десятичный разделитель, пробелы убираются.
    Вес должен укладываться в границы из данные/cities.py.
    """
    raw = (text or "").replace(",", ".").replace(" ", "").strip()
    try:
        weight = float(raw)
    except ValueError:
        return None

    if not MIN_WEIGHT <= weight <= MAX_WEIGHT:
        return None
    return weight


async def reset_dialog(message: Message) -> None:
    """Сбрасывает состояние диалога для этого чата."""
    await STATE_DISPENSER.delete(message.peer_id)


async def state_payload(message: Message) -> dict:
    """Данные, накопленные в состоянии: город, вес, стоимость, имя."""
    peer = await STATE_DISPENSER.get(message.peer_id)
    return dict(peer.payload) if peer is not None else {}


async def set_state(
    message: Message,
    state: BaseStateGroup,
    **payload: object,
) -> None:
    """Переводит диалог в новое состояние с данными в payload."""
    await STATE_DISPENSER.set(message.peer_id, state, **payload)


# Подписи кнопок: если такой текст пришёл в поле формы, это нажатие
# кнопки, а не имя и не телефон.
BUTTON_TEXTS = {
    "поехали",
    "рассчитать стоимость",
    "оформить заявку",
    "в главное меню",
    *[city.lower() for city in CITIES],
}


def state_repr(state: BaseStateGroup) -> str:
    """Имя состояния в том виде, в каком его хранит vkbottle.

    vkbottle пишет «Группа:значение», например
    «OrderStates:waiting_phone»; с такой строкой и сравниваем.
    """
    return f"{state.__class__.__name__}:{state.value}"


async def current_state(message: Message) -> str | None:
    """Состояние диалога в этом чате или None, если диалог не начат."""
    peer = await STATE_DISPENSER.get(message.peer_id)
    return None if peer is None else str(peer.state)


async def in_states(message: Message, *states: BaseStateGroup) -> bool:
    """True, если диалог стоит на одном из перечисленных шагов."""
    state = await current_state(message)
    return state in {state_repr(item) for item in states}


def log_step(step: str, message: Message) -> None:
    """Пишет в лог, что пришло на шаге: текст и ключи payload.

    Без этой строки не видно, нажали кнопку или написали текст,
    и на каком шаге диалог свернул: payload кнопки приходит пустым,
    если человек набрал подпись руками.
    """
    payload = message.get_payload_json() or {}
    logging.info(
        "Шаг «%s»: text=%r, payload=%s",
        step,
        (message.text or "")[:40],
        sorted(payload) or "нет",
    )


async def repeat_form_step(message: Message) -> None:
    """Повторяет текущий вопрос формы заявки, данные не теряются.

    Нужен, когда на шаге формы нажали кнопку из старого сообщения:
    диалог остаётся там же, а человек видит, что от него ждут.
    """
    if await in_states(message, OrderStates.WAITING_NAME):
        await message.answer(ASK_NAME_TEXT)
    else:
        await message.answer(ASK_PHONE_TEXT)


async def exit_form_on_command(message: Message) -> bool:
    """True, если вместо данных пришла команда: шаг прерываем.

    Проверка стоит первой строкой в каждом текстовом шаге: вес, имя
    и телефон — свободный текст, и без проверки «/start» мог бы уйти
    в поле заявки.
    """
    text = (message.text or "").strip()
    if not text.startswith("/"):
        return False

    await on_start(message)
    return True


# --- Обработчики -------------------------------------------------------------
async def on_start(message: Message) -> None:
    """Приветствие и меню; «Начать» и /start сбрасывают диалог."""
    log_step("начать", message)
    await reset_dialog(message)
    await message.answer(WELCOME_TEXT, keyboard=welcome_keyboard())


async def on_calc_start(message: Message) -> None:
    """«Рассчитать стоимость»: спрашиваем город отправления."""
    log_step("расчёт", message)
    await set_state(message, CalcStates.WAITING_ORIGIN)
    await message.answer(ASK_ORIGIN_TEXT, keyboard=cities_keyboard("origin"))


async def on_origin(message: Message) -> None:
    """Город отправления выбран кнопкой: сохраняем и спрашиваем назначение.

    Если диалог уже в форме заявки, кнопку города новой командой не
    считаем: иначе нажатие в старом сообщении сбило бы введённое имя.
    """
    log_step("откуда", message)

    if await in_states(
        message,
        OrderStates.WAITING_NAME,
        OrderStates.WAITING_PHONE,
    ):
        await repeat_form_step(message)
        return

    payload = message.get_payload_json() or {}
    origin = payload.get("city")
    if origin not in ORIGIN_RATES:
        await set_state(message, CalcStates.WAITING_ORIGIN)
        await message.answer(
            ORIGIN_LOST_TEXT,
            keyboard=cities_keyboard("origin"),
        )
        return

    await set_state(message, CalcStates.WAITING_CITY, origin=origin)
    await message.answer(ASK_CITY_TEXT, keyboard=cities_keyboard("city"))


async def on_city(message: Message) -> None:
    """Город назначения выбран кнопкой: сохраняем и спрашиваем вес.

    Если диалог уже в форме заявки, кнопку города новой командой не
    считаем: иначе нажатие в старом сообщении сбило бы введённое имя
    и человек пропустил бы расчёт. Если города отправления в
    состоянии нет (кнопку нажали из старого сообщения), расчёт
    начинается заново с вопроса «Откуда везём?».
    """
    log_step("город", message)

    if await in_states(
        message,
        OrderStates.WAITING_NAME,
        OrderStates.WAITING_PHONE,
    ):
        await repeat_form_step(message)
        return

    payload = message.get_payload_json() or {}
    city = payload.get("city")
    if city not in CITIES:
        await set_state(message, CalcStates.WAITING_CITY)
        await message.answer(CITY_LOST_TEXT, keyboard=cities_keyboard("city"))
        return

    origin = (await state_payload(message)).get("origin")
    if origin not in ORIGIN_RATES:
        await set_state(message, CalcStates.WAITING_ORIGIN)
        await message.answer(
            ORIGIN_LOST_TEXT,
            keyboard=cities_keyboard("origin"),
        )
        return

    await set_state(
        message,
        CalcStates.WAITING_WEIGHT,
        origin=origin,
        city=city,
    )
    await message.answer(ASK_WEIGHT_TEXT)


async def on_weight(message: Message) -> None:
    """Вес груза: считаем стоимость и показываем результат."""
    log_step("вес", message)

    if await exit_form_on_command(message):
        return

    weight = parse_weight(message.text)
    if weight is None:
        await message.answer(WEIGHT_ERROR_TEXT)
        return

    payload = await state_payload(message)
    origin = payload.get("origin")
    city = payload.get("city")
    if origin not in ORIGIN_RATES or city not in CITIES:
        # Города потерялись (например, диалог начали заново): без них
        # стоимость не посчитать, поэтому возвращаемся к отправлению.
        await set_state(message, CalcStates.WAITING_ORIGIN)
        await message.answer(
            ORIGIN_LOST_TEXT,
            keyboard=cities_keyboard("origin"),
        )
        return

    cost = calculate_cost(origin, city, weight)
    # Города, вес и стоимость остаются в состоянии: их возьмёт заявка,
    # если человек нажмёт «Оформить заявку» под результатом.
    await set_state(
        message,
        CalcStates.RESULT,
        origin=origin,
        city=city,
        weight=weight,
        cost=cost,
    )
    await message.answer(
        result_text(origin, city, weight, cost),
        keyboard=result_keyboard(),
    )


async def on_result_text(message: Message) -> None:
    """Текст на экране результата: подсказываем кнопки."""
    log_step("результат", message)
    if await exit_form_on_command(message):
        return
    await message.answer(RESULT_HINT_TEXT, keyboard=result_keyboard())


async def on_order_start(message: Message) -> None:
    """«Оформить заявку»: просим имя.

    Города, вес и стоимость берём из состояния, если перед заявкой был
    расчёт. Если заявка оформляется сразу из меню, их не будет (None).
    На шаге формы кнопка не начинает заявку заново — иначе человек
    теряет введённое имя или телефон.
    """
    log_step("оформить заявку", message)

    if await in_states(
        message,
        OrderStates.WAITING_NAME,
        OrderStates.WAITING_PHONE,
    ):
        await repeat_form_step(message)
        return

    payload = await state_payload(message)
    payload.pop("order_name", None)
    await STATE_DISPENSER.set(
        message.peer_id,
        OrderStates.WAITING_NAME,
        **payload,
    )
    await message.answer(ASK_NAME_TEXT)


async def on_order_name(message: Message) -> None:
    """Имя из заявки: проверяем длину и буквы, спрашиваем телефон.

    Подпись кнопки или набор цифр именем не считаем: иначе шаг
    «съедает» чужой текст, и человек пропускает вопрос.
    """
    log_step("имя", message)

    if await exit_form_on_command(message):
        return

    name = (message.text or "").strip()
    if (
        not 2 <= len(name) <= 64
        or not any(char.isalpha() for char in name)
        or name.lower() in BUTTON_TEXTS
    ):
        await message.answer(NAME_ERROR_TEXT)
        return

    payload = await state_payload(message)
    payload["order_name"] = name
    await STATE_DISPENSER.set(
        message.peer_id,
        OrderStates.WAITING_PHONE,
        **payload,
    )
    await message.answer(ASK_PHONE_TEXT)


async def on_order_phone(message: Message) -> None:
    """Телефон — последний шаг: сохраняем заявку в JSON.

    Телефоном считаем только строку с цифрами: подпись кнопки или
    случайный текст в заявку не попадут.
    """
    log_step("телефон", message)

    if await exit_form_on_command(message):
        return

    phone = (message.text or "").strip()
    digits = sum(char.isdigit() for char in phone)
    if (
        not 5 <= len(phone) <= 30
        or digits < 5
        or phone.lower() in BUTTON_TEXTS
    ):
        await message.answer(PHONE_ERROR_TEXT)
        return

    payload = await state_payload(message)
    name = payload.get("order_name", "")

    try:
        save_application(
            vk_id=message.from_id,
            name=name,
            phone=phone,
            city=payload.get("city"),
            weight=payload.get("weight"),
            cost=payload.get("cost"),
            origin=payload.get("origin"),
        )
    except OSError:
        # Файл недоступен (нет прав, диск занят). Состояние не снимаем:
        # человек может отправить телефон ещё раз.
        logging.exception("Не удалось сохранить заявку")
        await message.answer(SAVE_ERROR_TEXT)
        return

    await reset_dialog(message)
    await message.answer(THANKS_TEXT.format(name=name))


async def on_menu(message: Message) -> None:
    """«В главное меню»: сбрасываем диалог и показываем приветствие."""
    log_step("в меню", message)
    await on_start(message)


async def on_unknown(message: Message) -> None:
    """Любой другой текст: подсказка, как открыть меню."""
    log_step("не поняла", message)
    await message.answer(UNKNOWN_TEXT, keyboard=menu_keyboard())


# --- Сборка приложения -------------------------------------------------------
def register_handlers(bot: Bot) -> None:
    """Подключает обработчики к боту.

    Порядок важен: vkbottle проверяет обработчики по очереди и после
    первого совпадения останавливается (blocking=True). «Начать»
    и /start стоят первыми, поэтому команда работает из любого шага.
    Обработчик на любой текст — последний, иначе он перехватил бы всё.
    """
    bot.on.message(TextRule(START_TEXTS, ignore_case=True))(on_start)
    bot.on.message(PayloadContainsRule({"cmd": "calc"}))(on_calc_start)
    bot.on.message(PayloadContainsRule({"cmd": "origin"}))(on_origin)
    bot.on.message(PayloadContainsRule({"cmd": "city"}))(on_city)
    bot.on.message(PayloadContainsRule({"cmd": "order"}))(on_order_start)
    bot.on.message(PayloadContainsRule({"cmd": "menu"}))(on_menu)
    bot.on.message(StateRule(CalcStates.WAITING_WEIGHT))(on_weight)
    bot.on.message(StateRule(CalcStates.RESULT))(on_result_text)
    bot.on.message(StateRule(OrderStates.WAITING_NAME))(on_order_name)
    bot.on.message(StateRule(OrderStates.WAITING_PHONE))(on_order_phone)
    bot.on.message()(on_unknown)


def read_token() -> str:
    """Читает токен сообщества из окружения.

    Токен хранится только в .env — в коде и в репозитории его быть
    не должно.
    """
    token = os.getenv("VK_TOKEN", "").strip()
    if not token or token == "ваш_токен_здесь":
        raise RuntimeError(
            "Не найден VK_TOKEN. Скопируйте .env.example в .env и "
            "вставьте ключ доступа сообщества ВКонтакте: Управление → "
            "Работа с API → Ключ доступа."
        )
    return token


async def run_polling(bot: Bot) -> None:
    """Опрос ВКонтакте с повтором при сетевых сбоях.

    Если сеть или ВКонтакте недоступны, бот не завершается, а пробует
    снова каждые 15 секунд: как только связь появится, он начнёт
    принимать сообщения без перезапуска.
    """
    while True:
        try:
            await bot.run_polling()
            return
        except asyncio.CancelledError:
            raise
        except APIAuthError as error:
            raise RuntimeError(
                "ВКонтакте не принял токен (ошибка 5). Проверьте "
                "VK_TOKEN в .env: нужен ключ доступа сообщества, "
                "где включён Long Poll API."
            ) from error
        except VKAPIError as error:
            logging.warning(
                "ВКонтакте вернул ошибку %s (%s). Повтор через %s сек.",
                getattr(error, "code", "?"),
                error,
                RETRY_DELAY,
            )
        except Exception as error:
            logging.warning(
                "Связи с ВКонтакте нет (%s). Повтор через %s сек.",
                error.__class__.__name__,
                RETRY_DELAY,
            )
        await asyncio.sleep(RETRY_DELAY)


async def main() -> None:
    """Настраивает бота и запускает получение сообщений (Long Poll)."""
    # Токен читаем строго из .env рядом с bot.py: иначе python-dotenv
    # поднимается по дереву папок и может взять токен другого проекта.
    load_dotenv(dotenv_path=Path(__file__).with_name(".env"))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    # Один экземпляр на сообщество: иначе ответы дублируются.
    locker = take_instance_lock()
    if locker is None:
        logging.error(
            "Бот уже запущен в другом окне. Второй экземпляр не нужен: "
            "ВКонтакте доставляет сообщение каждому запущенному боту, "
            "и человек получает несколько одинаковых ответов. "
            "Закройте лишние окна и оставьте одно."
        )
        return

    bot = Bot(token=read_token(), state_dispenser=STATE_DISPENSER)
    register_handlers(bot)

    logging.info("Бот запущен, жду сообщения ВКонтакте")
    await run_polling(bot)



def run_check() -> None:
    """Самопроверка без токена и без сети.

    Собирает клавиатуры и регистрирует обработчики: если импорты или
    разметка кнопок сломаны, ошибка видна сразу, не дожидаясь ВК.
    """
    bot = Bot(token="check", state_dispenser=STATE_DISPENSER)
    register_handlers(bot)

    keyboards = {
        "приветствие": welcome_keyboard(),
        "меню": menu_keyboard(),
        "города отправления": cities_keyboard("origin"),
        "города назначения": cities_keyboard("city"),
        "результат": result_keyboard(),
    }
    for name, raw in keyboards.items():
        json.loads(raw)

    handlers = len(bot.labeler.message_view.handlers)
    print("Проверка пройдена: импорты и клавиатуры в порядке.")
    print(f"Клавиатуры собираются: {', '.join(keyboards)}.")
    print(f"Обработчиков зарегистрировано: {handlers}.")
    print(
        "Пример расчёта: Москва → Санкт-Петербург, 12,5 кг — "
        f"{calculate_cost('Москва', 'Санкт-Петербург', 12.5)} руб."
    )


if __name__ == "__main__":
    if "--check" in sys.argv[1:]:
        run_check()
    else:
        try:
            asyncio.run(main())
        except RuntimeError as error:
            # Понятное сообщение вместо трейсбека, если не заполнен .env
            # или ВКонтакте не принял токен.
            print(f"Бот не запущен: {error}")
            sys.exit(1)
        except KeyboardInterrupt:
            print("Бот остановлен вручную.")

