from django.test import TestCase
from portal.templatetags.custom_filters import (
    get_item, dict_get, parse_json_compulsory, dict_get_index,
    split, sum_balance, get_stream_name, get_subject_name,
    get_subject_scores, count_in_range,
)


class GetItemFilterTests(TestCase):
    def test_existing_key(self):
        self.assertEqual(get_item({'a': 1, 'b': 2}, 'a'), 1)

    def test_missing_key(self):
        self.assertIsNone(get_item({'a': 1}, 'z'))

    def test_empty_dict(self):
        self.assertIsNone(get_item({}, 'x'))


class DictGetFilterTests(TestCase):
    def test_none_dictionary(self):
        self.assertIsNone(dict_get(None, 'key'))

    def test_none_key(self):
        self.assertIsNone(dict_get({'a': 1}, None))

    def test_string_key(self):
        self.assertEqual(dict_get({'name': 'John'}, 'name'), 'John')

    def test_int_key_as_string(self):
        self.assertEqual(dict_get({5: 'five'}, '5'), 'five')

    def test_string_key_with_int_lookup(self):
        self.assertEqual(dict_get({'weight_5': 100}, 'weight_5'), 100)

    def test_key_not_found(self):
        self.assertIsNone(dict_get({'a': 1}, 'missing'))

    def test_non_numeric_key_fallback(self):
        self.assertIsNone(dict_get({'a': 1}, 'xyz'))


class ParseJsonCompulsoryTests(TestCase):
    def test_valid_json_with_compulsory(self):
        result = parse_json_compulsory('{"compulsory_subjects": ["Math", "English"]}')
        self.assertEqual(result, ["Math", "English"])

    def test_valid_json_without_compulsory(self):
        result = parse_json_compulsory('{"other_field": "value"}')
        self.assertEqual(result, [])

    def test_empty_string(self):
        self.assertEqual(parse_json_compulsory(''), [])

    def test_none_input(self):
        self.assertEqual(parse_json_compulsory(None), [])

    def test_invalid_json(self):
        self.assertEqual(parse_json_compulsory('not valid json'), [])

    def test_non_string_type(self):
        self.assertEqual(parse_json_compulsory(123), [])


class DictGetIndexTests(TestCase):
    def test_valid_index(self):
        self.assertEqual(dict_get_index(['a', 'b', 'c'], 1), 'b')

    def test_zero_index(self):
        self.assertEqual(dict_get_index(['first', 'second'], 0), 'first')

    def test_out_of_range(self):
        self.assertEqual(dict_get_index(['a'], 5), "-")

    def test_none_list(self):
        self.assertEqual(dict_get_index(None, 0), "-")

    def test_invalid_index(self):
        self.assertEqual(dict_get_index(['a', 'b'], 'xyz'), "-")


class SplitFilterTests(TestCase):
    def test_split_comma(self):
        self.assertEqual(split("a,b,c", ","), ['a', 'b', 'c'])

    def test_split_space(self):
        self.assertEqual(split("hello world", " "), ['hello', 'world'])

    def test_split_no_delimiter(self):
        self.assertEqual(split("abc", ","), ['abc'])


class SumBalanceFilterTests(TestCase):
    def test_none_fees(self):
        self.assertEqual(sum_balance(None), 0)

    def test_empty_fees(self):
        self.assertEqual(sum_balance([]), 0)

    def test_fees_with_balances(self):
        class MockFee:
            def __init__(self, balance):
                self.balance = balance

        fees = [MockFee(100), MockFee(200), MockFee(50)]
        self.assertEqual(sum_balance(fees), 350)


class GetSubjectScoresTests(TestCase):
    def test_empty_rankings(self):
        self.assertEqual(get_subject_scores(None, 'math'), [])
        self.assertEqual(get_subject_scores([], 'math'), [])

    def test_valid_scores(self):
        rankings = [
            {'subject_results': {'math': 85, 'eng': 70}},
            {'subject_results': {'math': 90, 'eng': 65}},
            {'subject_results': {'math': '-', 'eng': 80}},
        ]
        result = get_subject_scores(rankings, 'math')
        self.assertEqual(result, [85.0, 90.0])

    def test_missing_subject(self):
        rankings = [
            {'subject_results': {'math': 85}},
        ]
        result = get_subject_scores(rankings, 'science')
        self.assertEqual(result, [])


class CountInRangeTests(TestCase):
    def test_empty_scores(self):
        self.assertEqual(count_in_range(None, "0,39"), 0)
        self.assertEqual(count_in_range([], "0,39"), 0)

    def test_count_below_40(self):
        scores = [10.0, 25.0, 39.0, 40.0, 85.0]
        self.assertEqual(count_in_range(scores, "0,39"), 3)

    def test_count_above_80(self):
        scores = [10.0, 50.0, 80.0, 90.0, 100.0]
        self.assertEqual(count_in_range(scores, "80,100"), 3)

    def test_invalid_range_str(self):
        self.assertEqual(count_in_range([50.0], ""), 0)
        self.assertEqual(count_in_range([50.0], "invalid"), 0)

    def test_none_range(self):
        self.assertEqual(count_in_range([50.0], None), 0)
