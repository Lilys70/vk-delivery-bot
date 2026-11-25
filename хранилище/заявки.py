"""Сохранение заявок на доставку в JSON.

Заявки лежат в хранилище/заявки.json рядом с кодом: файл читается
и переписывается целиком при каждом сохранении. Заявок в учебном
проекте десятки, поэтому отдельная база данных не нужна — интеграции
с Битрикс24 в Проекте 5 нет, все заявки остаются в файле.

Если файл повреждён (битый JSON или неожиданный формат), его копия
уходит в хранилище/заявки.битые.<дата-время>.json, а работа
продолжается с чистого списка: данные не теряются и бот не падает.
"""

import json
import logging
import shutil
from datetime import datetime
from pathlib import Path

# Папка хранилища и файл заявок рядом с этим модулем.
STORAGE_DIR = Path(__file__).resolve().parent
APPLICATIONS_FILE = STORAGE_DIR / "заявки.json"


def current_timestamp() -> str:
    """Текущее время в формате ISO 8601 с часовым поясом машины."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _backup_broken(path: Path) -> Path:
    """Кладёт копию повреждённого файла рядом и возвращает путь копии.

    Копия нужна, чтобы данные пользователей можно было посмотреть
    руками, прежде чем файл будет перезаписан.
    """
    # Микросекунды в имени: две поломки в одну секунду не затрут
    # копию друг друга.
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = path.with_name(f"{path.stem}.битые.{stamp}{path.suffix}")
    counter = 1
    while backup.exists():
        backup = path.with_name(
            f"{path.stem}.битые.{stamp}-{counter}{path.suffix}"
        )
        counter += 1
    shutil.copy2(path, backup)
    logging.warning("Файл %s повреждён, копия: %s", path.name, backup.name)
    return backup


def load_applications(path: Path | None = None) -> list[dict]:
    """Читает список заявок из файла.

    Нет файла — возвращает пустой список. Битый JSON или не список
    внутри файла — откладывает копию и возвращает пустой список,
    чтобы сохранение новой заявки могло начаться заново.
    """
    target = Path(path) if path is not None else APPLICATIONS_FILE
    if not target.is_file():
        return []

    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        _backup_broken(target)
        return []

    if not isinstance(data, list):
        _backup_broken(target)
        return []

    return data


def save_application(
    vk_id: int,
    name: str,
    phone: str,
    city: str | None,
    weight: float | None,
    cost: int | None,
    origin: str | None = None,
    path: Path | None = None,
) -> dict:
    """Дописывает заявку в хранилище/заявки.json и возвращает её запись.

    vk_id — id пользователя ВКонтакте (from_id сообщения), origin —
    город отправления, city — город назначения, weight и cost — данные
    расчёта. Если заявку оформили без расчёта, они None.
    Время ставится сразу в ISO 8601. Файл переписывается через
    временный: если запись прервётся, старый файл останется целым.
    """
    target = Path(path) if path is not None else APPLICATIONS_FILE

    application = {
        "timestamp": current_timestamp(),
        "vk_id": vk_id,
        "name": name,
        "phone": phone,
        "origin": origin,
        "city": city,
        "weight": weight,
        "cost": cost,
    }

    applications = load_applications(target)
    applications.append(application)

    target.parent.mkdir(parents=True, exist_ok=True)
    temp_file = target.with_name(target.name + ".tmp")
    temp_file.write_text(
        json.dumps(applications, ensure_ascii=False, indent=4) + "\n",
        encoding="utf-8",
    )
    temp_file.replace(target)

    logging.info(
        "Заявка сохранена: vk_id=%s, всего заявок %s",
        vk_id,
        len(applications),
    )
    return application
