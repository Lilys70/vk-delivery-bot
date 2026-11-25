"""Тесты расчёта стоимости и разбора веса из сообщения.

Что проверяем:
- формулу из ТЗ: стоимость = ставка отправления + вес * RATE_PER_KG
  + надбавка города назначения;
- все четыре города на обоих шагах: и «откуда», и «куда»;
- что смена города отправления меняет цену при том же маршруте;
- границы допустимого веса MIN_WEIGHT и MAX_WEIGHT;
- что стоимость — целое число рублей;
- разбор веса из текста: запятая, пробелы, мусор, отрицательные числа;
- текст результата, который увидит пользователь.

ВКонтакте и сеть здесь не нужны: проверяется арифметика и разбор
ввода, поэтому тесты идут за доли секунды.
"""

import unittest

from bot import parse_weight, result_text
from данные.cities import (
    CITIES,
    MAX_WEIGHT,
    MIN_WEIGHT,
    ORIGIN_RATES,
    RATE_PER_KG,
    calculate_cost,
)


class CostFormulaTestCase(unittest.TestCase):
    """Стоимость по формуле из ТЗ для всех пар городов."""

    def test_formula_uses_origin_rate_and_surcharge(self):
        """Ставка отправления + вес * ставка + надбавка назначения."""
        for origin, base_rate in ORIGIN_RATES.items():
            for destination, surcharge in CITIES.items():
                with self.subTest(origin=origin, destination=destination):
                    expected = base_rate + 5 * RATE_PER_KG + surcharge
                    self.assertEqual(
                        calculate_cost(origin, destination, 5),
                        expected,
                    )

    def test_moscow_to_moscow_12_5_kg(self):
        """Москва → Москва, 12.5 кг: 500 + 1250 + 500 = 2250 руб."""
        self.assertEqual(calculate_cost("Москва", "Москва", 12.5), 2250)

    def test_moscow_to_spb_12_5_kg(self):
        """Москва → Санкт-Петербург: 500 + 1250 + 300 = 2050 руб."""
        self.assertEqual(
            calculate_cost("Москва", "Санкт-Петербург", 12.5),
            2050,
        )

    def test_novosibirsk_to_ekaterinburg_1_kg(self):
        """Новосибирск → Екатеринбург, 1 кг: 600 + 100 + 150 = 850 руб."""
        self.assertEqual(
            calculate_cost("Новосибирск", "Екатеринбург", 1),
            850,
        )

    def test_max_weight(self):
        """Максимальные 10000 кг из Москвы в Москву: 1 001 000 руб."""
        self.assertEqual(
            calculate_cost("Москва", "Москва", MAX_WEIGHT),
            1001000,
        )

    def test_different_origin_changes_cost(self):
        """Один маршрут, разные города отправления — разная цена."""
        from_moscow = calculate_cost("Москва", "Санкт-Петербург", 5)
        from_novosibirsk = calculate_cost(
            "Новосибирск",
            "Санкт-Петербург",
            5,
        )
        self.assertEqual(from_novosibirsk - from_moscow, 100)

    def test_cost_is_integer(self):
        """Стоимость всегда целое число рублей, без копеек."""
        for weight in (0.1, 0.33, 1, 12.5, 99.9):
            with self.subTest(weight=weight):
                self.assertIsInstance(
                    calculate_cost("Москва", "Москва", weight),
                    int,
                )

    def test_every_kg_adds_rate_per_kg(self):
        """Разница между 7 и 6 кг равна ставке за килограмм."""
        for origin in ORIGIN_RATES:
            for destination in CITIES:
                with self.subTest(origin=origin, destination=destination):
                    difference = (
                        calculate_cost(origin, destination, 7)
                        - calculate_cost(origin, destination, 6)
                    )
                    self.assertEqual(difference, RATE_PER_KG)

    def test_unknown_origin_raises_key_error(self):
        """Города отправления нет в справочнике — ошибка."""
        with self.assertRaises(KeyError):
            calculate_cost("Казань", "Москва", 5)

    def test_unknown_destination_raises_key_error(self):
        """Города назначения нет в справочнике — ошибка, а не 0 руб."""
        with self.assertRaises(KeyError):
            calculate_cost("Москва", "Казань", 5)


class ParseWeightTestCase(unittest.TestCase):
    """Вес приходит текстом: разбираем точку, запятую и пробелы."""

    def test_point_and_comma(self):
        """«12.5» и «12,5» — один и тот же вес."""
        self.assertEqual(parse_weight("12.5"), 12.5)
        self.assertEqual(parse_weight("12,5"), 12.5)

    def test_spaces_around_number(self):
        """Пробелы вокруг числа не мешают."""
        self.assertEqual(parse_weight("  7  "), 7.0)

    def test_integer_weight(self):
        """Целое число тоже принимается."""
        self.assertEqual(parse_weight("3"), 3.0)

    def test_min_and_max_weight(self):
        """Границы диапазона входят в допустимый вес."""
        self.assertEqual(parse_weight(str(MIN_WEIGHT)), MIN_WEIGHT)
        self.assertEqual(parse_weight(str(MAX_WEIGHT)), MAX_WEIGHT)

    def test_text_instead_of_number(self):
        """Слова и пустая строка — не вес."""
        for text in ("", "  ", "два килограмма", "12 кг", ","):
            with self.subTest(text=text):
                self.assertIsNone(parse_weight(text))

    def test_out_of_range(self):
        """Ноль, отрицательный вес и перегруз не проходят."""
        for text in ("0", "-5", str(MAX_WEIGHT + 1)):
            with self.subTest(text=text):
                self.assertIsNone(parse_weight(text))


class ResultTextTestCase(unittest.TestCase):
    """Текст результата должен называть оба города, вес и сумму."""

    def test_result_contains_cities_weight_and_cost(self):
        text = result_text("Москва", "Санкт-Петербург", 12.5, 2050)
        self.assertIn("Москва", text)
        self.assertIn("Санкт-Петербург", text)
        self.assertIn("12.5", text)
        self.assertIn("2050", text)
        self.assertIn("руб.", text)

    def test_result_shows_route_with_arrow(self):
        """Маршрут в тексте читается как «откуда → куда»."""
        text = result_text("Москва", "Новосибирск", 3, 1000)
        self.assertIn("Москва → Новосибирск", text)


if __name__ == "__main__":
    unittest.main()
