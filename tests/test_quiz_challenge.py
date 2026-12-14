"""Age 10–11 quiz bank: size, unique answers, and the sums it claims."""

import re

from quiz_challenge import challenge_questions


def test_challenge_bank_is_large_and_well_formed():
    assert len(challenge_questions) >= 150
    seen = set()
    for question in challenge_questions:
        assert question['difficulty'] == 'challenge'
        assert question['type'] == 'fact'
        assert question['question'] not in seen
        seen.add(question['question'])
        assert question['answer'] in question['choices']
        assert len(question['choices']) == 4
        assert len(set(question['choices'])) == 4
        assert question['answer'].lower() not in {
            'color', 'favorite', 'neighbor', 'meter', 'jewelry', 'gray', 'tire',
        }


def test_generated_arithmetic_matches_the_question():
    checked = 0
    for question in challenge_questions:
        text = question['question']
        times = re.fullmatch(r'What is (\d+) × (\d+)\?', text)
        if times:
            left, right = int(times.group(1)), int(times.group(2))
            assert question['answer'] == str(left * right)
            checked += 1
            continue
        fraction = re.fullmatch(r'What is (\d+)/(\d+) of (\d+)\?', text)
        if fraction:
            numerator, denominator, total = (int(fraction.group(1)), int(fraction.group(2)), int(fraction.group(3)))
            assert total % denominator == 0
            assert question['answer'] == str(total // denominator * numerator)
            checked += 1
            continue
        percent = re.fullmatch(r'What is (\d+)% of (\d+)\?', text)
        if percent:
            rate, total = int(percent.group(1)), int(percent.group(2))
            assert (total * rate) % 100 == 0
            assert question['answer'] == str(total * rate // 100)
            checked += 1
    assert checked >= 40


def test_checked_facts_for_a_ten_year_old():
    by_question = {item['question']: item['answer'] for item in challenge_questions}
    expected = {
        'What is the capital city of Australia?': 'Canberra',
        'What is the capital city of Victoria?': 'Melbourne',
        'What is the capital of New Zealand?': 'Wellington',
        'In which year did the First Fleet arrive in Australia?': '1788',
        'In which year did the Australian colonies federate?': '1901',
        'When is ANZAC Day?': '25 April',
        'Who is Australia’s head of government?': 'The Prime Minister',
        'Uluru is in which territory?': 'Northern Territory',
        'The Great Barrier Reef lies off the coast of which state?': 'Queensland',
        'How many states does Australia have?': '6',
        'At what temperature does pure water freeze?': '0 °C',
        'At what temperature does pure water boil at sea level?': '100 °C',
        'How many planets orbit the Sun?': '8',
        'What is the chemical formula for water?': 'H2O',
        'How many legs does an insect have?': '6',
        'How many legs does a spider have?': '8',
        'Which is the correct Australian spelling of the one you like best?': 'favourite',
        'Which is the correct Australian spelling of red, blue and green as a group?': 'colour',
        'Which is the Australian spelling of the unit equal to 100 centimetres?': 'metre',
        'What is 1/2 + 1/4?': '3/4',
        'What is 1/2 + 1/3?': '5/6',
        'What is 5/8 − 1/4?': '3/8',
        'What is 7/10 − 1/2?': '1/5',
        'Which is larger: 3/4 or 2/3?': '3/4',
        'A bus leaves at 8:15 am. The trip takes 50 minutes. What time does it arrive?': '9:05 am',
        'Pencils cost $1.20 each. Mia buys 4. How much does she pay?': '$4.80',
        'Tom has $20. He spends $6.50 and then $4.25. How much is left?': '$9.25',
        'A $40 game is discounted by 15%. What is the sale price?': '$34.00',
        'Five notebooks cost $12.50 altogether. What does one notebook cost?': '$2.50',
        'Eight friends share $36 equally. How much does each friend get?': '$4.50',
        'What is the value of the 7 in 3,742?': '700',
        'What is 4,650 rounded to the nearest thousand?': '5,000',
        'Which of these is a prime number?': '29',
        'How many days are in a fortnight?': '14',
        'What percent is Australia’s GST?': '10%',
    }
    for question, answer in expected.items():
        assert by_question[question] == answer
