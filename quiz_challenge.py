"""Challenge quiz bank for ages 10–11 (Australian Year 4/5).

Maths answers are calculated here so the stored choice matches the sum.
Knowledge answers use Australian spelling. The easier animal and early-primary
bank stays in quiz_questions.py for younger children.
"""
from decimal import Decimal, ROUND_HALF_UP


def _text_number(value):
    if isinstance(value, str):
        return value
    if isinstance(value, Decimal):
        quantized = value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        text = format(quantized, 'f')
        if '.' in text:
            text = text.rstrip('0').rstrip('.')
        return text
    return str(value)


def _question(question, answer, wrongs):
    answer_text = _text_number(answer)
    wrong_text = [_text_number(item) for item in wrongs]
    choices = [answer_text] + wrong_text
    if len(choices) < 4:
        raise ValueError('Need four choices: ' + question)
    if len(set(choices)) != len(choices):
        raise ValueError('Duplicate choice: ' + question + ' ' + repr(choices))
    if answer_text not in choices:
        raise ValueError('Answer missing: ' + question)
    return {
        'type': 'fact',
        'question': question,
        'choices': choices[:4],
        'answer': answer_text,
        'difficulty': 'challenge',
    }


def _int_wrongs(answer):
    wrongs = []
    for candidate in (
        answer + 10, answer - 10, answer + 2, answer - 1,
        answer + 5, answer - 4, answer + 12, answer - 6,
    ):
        if candidate != answer and candidate > 0 and str(candidate) not in wrongs:
            wrongs.append(str(candidate))
        if len(wrongs) == 3:
            return wrongs
    raise ValueError('Not enough wrong answers for ' + str(answer))


def _decimal_wrongs(answer):
    offsets = (
        Decimal('0.1'), Decimal('-0.1'), Decimal('1'),
        Decimal('-1'), Decimal('0.2'), Decimal('0.5'), Decimal('-0.5'),
    )
    wrongs = []
    for offset in offsets:
        candidate = answer + offset
        text = _text_number(candidate)
        if candidate != answer and text not in wrongs and not text.startswith('-'):
            wrongs.append(text)
        if len(wrongs) == 3:
            return wrongs
    raise ValueError('Not enough decimal wrongs for ' + str(answer))


def _money(cents):
    cents = int(cents)
    sign = '-' if cents < 0 else ''
    cents = abs(cents)
    return '{}{}.{:02d}'.format(sign + '$', cents // 100, cents % 100)


def _money_wrongs(cents):
    wrongs = []
    for delta in (100, -100, 50, -50, 25, 10, -10, 200):
        candidate = cents + delta
        if candidate <= 0 or candidate == cents:
            continue
        text = _money(candidate)
        if text not in wrongs:
            wrongs.append(text)
        if len(wrongs) == 3:
            return wrongs
    raise ValueError('Not enough money wrongs for ' + str(cents))


def _times_tables():
    pairs = (
        (6, 7), (6, 8), (6, 9), (6, 12),
        (7, 7), (7, 8), (7, 9), (7, 12),
        (8, 8), (8, 9), (8, 12),
        (9, 9), (9, 12),
        (11, 7), (11, 8), (11, 11), (11, 12),
        (12, 9), (12, 12),
        (4, 12), (5, 12), (3, 12), (9, 6), (8, 6),
    )
    questions = []
    for left, right in pairs:
        product = left * right
        questions.append(_question(
            'What is {} × {}?'.format(left, right),
            product,
            _int_wrongs(product),
        ))
    return questions


def _fractions():
    questions = []
    of_a_number = (
        ('What is 1/2 of 36?', 18),
        ('What is 1/4 of 48?', 12),
        ('What is 3/4 of 20?', 15),
        ('What is 2/3 of 18?', 12),
        ('What is 3/5 of 40?', 24),
        ('What is 1/5 of 45?', 9),
        ('What is 2/5 of 35?', 14),
        ('What is 5/6 of 30?', 25),
        ('What is 3/8 of 32?', 12),
        ('What is 1/3 of 27?', 9),
        ('What is 4/7 of 28?', 16),
        ('What is 2/9 of 45?', 10),
        ('What is 3/10 of 70?', 21),
        ('What is 5/8 of 40?', 25),
        ('What is 3/4 of 36?', 27),
        ('What is 2/3 of 24?', 16),
    )
    for prompt, answer in of_a_number:
        questions.append(_question(prompt, answer, _int_wrongs(answer)))
    sums = (
        ('What is 1/2 + 1/4?', '3/4', ('1/4', '2/4', '1/2')),
        ('What is 1/2 + 1/3?', '5/6', ('2/5', '3/6', '4/5')),
        ('What is 3/4 − 1/4?', '1/2', ('1/4', '2/4', '1')),
        ('What is 2/3 + 1/3?', '1', ('1/3', '2/3', '3/3')),
        ('What is 5/8 − 1/4?', '3/8', ('4/8', '1/8', '4/4')),
        ('What is 1/2 + 1/8?', '5/8', ('3/8', '6/8', '2/8')),
        ('What is 3/5 + 1/5?', '4/5', ('3/5', '2/5', '1')),
        ('What is 7/10 − 1/2?', '1/5', ('6/10', '3/10', '1/2')),
        ('Which fraction equals 2/4?', '1/2', ('1/4', '2/8', '3/4')),
        ('Which fraction equals 0.25?', '1/4', ('1/2', '2/5', '1/5')),
        ('Which decimal equals 3/4?', '0.75', ('0.34', '0.25', '3.4')),
        ('Which is larger?', '3/4', ('2/3', '1/2', '3/5')),
    )
    for prompt, answer, wrongs in sums:
        if prompt == 'Which is larger?':
            prompt = 'Which is larger: 3/4 or 2/3?'
            # The choices must include both fractions being compared.
            questions.append(_question(prompt, '3/4', ('2/3', '1/2', '3/5')))
        else:
            questions.append(_question(prompt, answer, wrongs))
    return questions


def _percentages():
    rows = (
        ('What is 10% of 80?', 8),
        ('What is 25% of 60?', 15),
        ('What is 50% of 46?', 23),
        ('What is 20% of 45?', 9),
        ('What is 75% of 40?', 30),
        ('What is 10% of 250?', 25),
        ('What is 5% of 200?', 10),
        ('What is 15% of 40?', 6),
        ('What is 30% of 90?', 27),
        ('What is 40% of 50?', 20),
        ('What is 25% of 200?', 50),
        ('What is 20% of 35?', 7),
        ('What is 1% of 300?', 3),
        ('What is 50% of 90?', 45),
    )
    return [
        _question(prompt, answer, _int_wrongs(answer))
        for prompt, answer in rows
    ]


def _decimals():
    rows = (
        ('What is 2.5 + 1.4?', Decimal('3.9')),
        ('What is 6.8 − 2.3?', Decimal('4.5')),
        ('What is 0.6 + 0.7?', Decimal('1.3')),
        ('What is 4.05 + 1.2?', Decimal('5.25')),
        ('What is 3 × 0.4?', Decimal('1.2')),
        ('What is 1.5 × 4?', Decimal('6')),
        ('What is 7.2 ÷ 8?', Decimal('0.9')),
        ('What is 3.6 + 2.45?', Decimal('6.05')),
        ('What is 12.6 − 8.9?', Decimal('3.7')),
        ('What is 0.2 × 0.5?', Decimal('0.1')),
        ('What is half of 2.5?', Decimal('1.25')),
        ('What is 2.5 + 1.75?', Decimal('4.25')),
    )
    questions = [
        _question(prompt, answer, _decimal_wrongs(answer))
        for prompt, answer in rows
    ]
    questions.append(_question(
        'Which decimal is larger: 0.8 or 0.75?',
        '0.8',
        ('0.75', '0.08', '0.7'),
    ))
    questions.append(_question(
        'Which is smallest: 0.5, 0.05 or 0.45?',
        '0.05',
        ('0.5', '0.45', '0.15'),
    ))
    questions.append(_question(
        'What is 4.67 rounded to the nearest whole number?',
        '5',
        ('4', '4.7', '46'),
    ))
    questions.append(_question(
        'What is 3.41 rounded to 1 decimal place?',
        '3.4',
        ('3.5', '3', '4.4'),
    ))
    return questions


def _word_problems():
    pencil = 120 * 4
    change = 2000 - 650 - 425
    sale = 40 * 85
    notebooks = 1250 // 5
    book = 18 * 2 // 3
    questions = [
        _question(
            'Pencils cost $1.20 each. Mia buys 4. How much does she pay?',
            _money(pencil),
            _money_wrongs(pencil),
        ),
        _question(
            'A bus leaves at 8:15 am. The trip takes 50 minutes. What time does it arrive?',
            '9:05 am',
            ('8:65 am', '9:15 am', '8:50 am'),
        ),
        _question(
            'There are 3 packets of 12 biscuits. After 7 are eaten, how many are left?',
            3 * 12 - 7,
            _int_wrongs(3 * 12 - 7),
        ),
        _question(
            'A movie runs for 1 hour 45 minutes. How many minutes is that?',
            105,
            _int_wrongs(105),
        ),
        _question(
            'Tom has $20. He spends $6.50 and then $4.25. How much is left?',
            _money(change),
            _money_wrongs(change),
        ),
        _question(
            'A class has 24 students. 3/8 of them are boys. How many boys are there?',
            24 * 3 // 8,
            _int_wrongs(24 * 3 // 8),
        ),
        _question(
            'A recipe uses 250 mL of milk for 4 people. How much milk is needed for 8 people?',
            '500 mL',
            ('125 mL', '750 mL', '1000 mL'),
        ),
        _question(
            'A car travels at 60 km/h for 2.5 hours. How far does it go?',
            '150 km',
            ('120 km', '180 km', '62.5 km'),
        ),
        _question(
            'A $40 game is discounted by 15%. What is the sale price?',
            _money(sale),
            _money_wrongs(sale),
        ),
        _question(
            'A tank holds 48 litres and is 3/4 full. How many litres are in it?',
            48 * 3 // 4,
            _int_wrongs(48 * 3 // 4),
        ),
        _question(
            'Year 5 has 28 children. 1/4 walk to school. How many walk?',
            28 // 4,
            _int_wrongs(28 // 4),
        ),
        _question(
            'Ava has 6 sheets of 12 stickers. She gives away 1/3 of them. How many does she keep?',
            6 * 12 - (6 * 12 // 3),
            _int_wrongs(6 * 12 - (6 * 12 // 3)),
        ),
        _question(
            'A book has 180 pages. Sam has read 2/5 of it. How many pages has he read?',
            180 * 2 // 5,
            _int_wrongs(180 * 2 // 5),
        ),
        _question(
            'A rectangular yard is 12 m long and 8 m wide. How much fencing goes around it?',
            '40 m',
            ('20 m', '96 m', '32 m'),
        ),
        _question(
            'Eight friends share $36 equally. How much does each friend get?',
            _money(3600 // 8),
            _money_wrongs(3600 // 8),
        ),
        _question(
            'The temperature rises from 17 °C to 23 °C. By how many degrees does it rise?',
            23 - 17,
            _int_wrongs(23 - 17),
        ),
        _question(
            'A class of 30 students sits a test. 40% get an A. How many get an A?',
            30 * 40 // 100,
            _int_wrongs(30 * 40 // 100),
        ),
        _question(
            'Noah saves $8 a week for 12 weeks. How much does he save?',
            _money(8 * 12 * 100),
            _money_wrongs(8 * 12 * 100),
        ),
        _question(
            'A square tile has sides of 9 cm. What is its area?',
            '81 cm²',
            ('36 cm²', '18 cm²', '72 cm²'),
        ),
        _question(
            'How many centimetres are in 3/10 of a metre?',
            30,
            _int_wrongs(30),
        ),
        _question(
            'How many metres are in 1.2 km?',
            1200,
            _int_wrongs(1200),
        ),
        _question(
            '4,500 metres is how many kilometres?',
            '4.5 km',
            ('45 km', '0.45 km', '450 km'),
        ),
        _question(
            'How many minutes are in 2 hours 20 minutes?',
            140,
            _int_wrongs(140),
        ),
        _question(
            'A shop is open from 9:30 am to 5:00 pm. How long is it open?',
            '7 hours 30 minutes',
            ('8 hours 30 minutes', '6 hours 30 minutes', '7 hours'),
        ),
        _question(
            'Five notebooks cost $12.50 altogether. What does one notebook cost?',
            _money(notebooks),
            _money_wrongs(notebooks),
        ),
        _question(
            'There are 7 rows of 9 chairs. How many chairs are there?',
            7 * 9,
            _int_wrongs(7 * 9),
        ),
        _question(
            'A book costs $18 and is reduced by 1/3. What is the sale price?',
            _money(book * 100),
            _money_wrongs(book * 100),
        ),
        _question(
            'What is the area of a rectangle that is 8 cm by 5 cm?',
            '40 cm²',
            ('26 cm²', '13 cm²', '80 cm²'),
        ),
        _question(
            'What is the perimeter of a square with sides of 9 cm?',
            '36 cm',
            ('18 cm', '81 cm', '27 cm'),
        ),
        _question(
            'GST in Australia is 10%. How much GST is charged on a $50 item?',
            _money(500),
            _money_wrongs(500),
        ),
    ]
    return questions


_KNOWLEDGE = (
    ('What is the capital city of Australia?', 'Canberra', ('Sydney', 'Melbourne', 'Brisbane')),
    ('What is the capital city of Victoria?', 'Melbourne', ('Sydney', 'Canberra', 'Hobart')),
    ('What is the capital city of New South Wales?', 'Sydney', ('Melbourne', 'Canberra', 'Newcastle')),
    ('What is the capital city of Queensland?', 'Brisbane', ('Cairns', 'Gold Coast', 'Sydney')),
    ('What is the capital city of South Australia?', 'Adelaide', ('Perth', 'Darwin', 'Melbourne')),
    ('What is the capital city of Western Australia?', 'Perth', ('Broome', 'Adelaide', 'Darwin')),
    ('What is the capital city of Tasmania?', 'Hobart', ('Launceston', 'Devonport', 'Melbourne')),
    ('What is the capital of the Northern Territory?', 'Darwin', ('Alice Springs', 'Katherine', 'Perth')),
    ('Which Australian state is the largest by area?', 'Western Australia', ('Queensland', 'New South Wales', 'South Australia')),
    ('Which Australian state has the most people?', 'New South Wales', ('Victoria', 'Queensland', 'Western Australia')),
    ('What is the highest mountain on the Australian mainland?', 'Mount Kosciuszko', ('Mount Townsend', 'Mount Wellington', 'Uluru')),
    ('Uluru is in which territory?', 'Northern Territory', ('South Australia', 'Queensland', 'Western Australia')),
    ('The Great Barrier Reef lies off the coast of which state?', 'Queensland', ('New South Wales', 'Western Australia', 'Tasmania')),
    ('Which ocean is on the west coast of Australia?', 'Indian Ocean', ('Pacific Ocean', 'Atlantic Ocean', 'Southern Ocean')),
    ('Which ocean is on the east coast of Australia?', 'Pacific Ocean', ('Indian Ocean', 'Atlantic Ocean', 'Arctic Ocean')),
    ('Which ocean lies directly south of Australia?', 'Southern Ocean', ('Arctic Ocean', 'Atlantic Ocean', 'Indian Ocean')),
    ('Bass Strait separates Tasmania from which state?', 'Victoria', ('New South Wales', 'South Australia', 'Queensland')),
    ('The Murray River forms much of the border between New South Wales and which state?', 'Victoria', ('Queensland', 'Tasmania', 'Western Australia')),
    ('How many states does Australia have?', '6', ('5', '7', '8')),
    ('What is Australia’s currency?', 'Australian dollar', ('Australian pound', 'Euro', 'US dollar')),
    ('In which city is the Sydney Opera House?', 'Sydney', ('Melbourne', 'Canberra', 'Brisbane')),
    ('Which of these is both a country and a continent?', 'Australia', ('Japan', 'Egypt', 'Italy')),
    ('The Tropic of Capricorn crosses which of these states?', 'Queensland', ('Victoria', 'Tasmania', 'South Australia')),
    ('What is the capital of New Zealand?', 'Wellington', ('Auckland', 'Christchurch', 'Sydney')),
    ('What is the capital of Japan?', 'Tokyo', ('Kyoto', 'Osaka', 'Seoul')),
    ('What is the capital of France?', 'Paris', ('Lyon', 'Marseille', 'Rome')),
    ('What is the capital of Italy?', 'Rome', ('Venice', 'Milan', 'Athens')),
    ('What is the capital of Egypt?', 'Cairo', ('Alexandria', 'Luxor', 'Nairobi')),
    ('What is the capital of the United Kingdom?', 'London', ('Manchester', 'Edinburgh', 'Dublin')),
    ('Which is the largest ocean on Earth?', 'Pacific Ocean', ('Atlantic Ocean', 'Indian Ocean', 'Southern Ocean')),
    ('Which continent has the most people?', 'Asia', ('Africa', 'Europe', 'North America')),
    ('Which continent has the largest land area?', 'Asia', ('Africa', 'North America', 'Europe')),
    ('The equator is which line of latitude?', '0 degrees', ('23 degrees', '45 degrees', '90 degrees')),
    ('The Prime Meridian passes through which place?', 'Greenwich', ('Paris', 'New York', 'Canberra')),
    ('In which country are the Pyramids of Giza?', 'Egypt', ('Greece', 'Mexico', 'India')),
    ('In which country is the Colosseum?', 'Italy', ('Greece', 'France', 'Spain')),
    ('Mount Everest is in which mountain range?', 'Himalayas', ('Andes', 'Alps', 'Rockies')),
    ('In which year did the First Fleet arrive in Australia?', '1788', ('1770', '1801', '1901')),
    ('Who commanded the First Fleet?', 'Arthur Phillip', ('James Cook', 'Matthew Flinders', 'Ned Kelly')),
    ('In which year did James Cook chart the east coast of Australia?', '1770', ('1788', '1606', '1851')),
    ('In which year did the Australian colonies federate?', '1901', ('1788', '1914', '1988')),
    ('When is ANZAC Day?', '25 April', ('26 January', '11 November', '25 December')),
    ('In which year did the First World War begin?', '1914', ('1918', '1939', '1901')),
    ('In which year did the Second World War end?', '1945', ('1939', '1918', '1941')),
    ('The Eureka Stockade took place at which Victorian town?', 'Ballarat', ('Bendigo', 'Geelong', 'Ballina')),
    ('About how long have Aboriginal and Torres Strait Islander peoples lived in Australia?', 'At least 60,000 years', ('About 2,000 years', 'About 200 years', 'About 6,000 years')),
    ('Who is Australia’s head of government?', 'The Prime Minister', ('The King', 'The Governor-General', 'The Chief Justice')),
    ('The ancient Olympic Games began in which country?', 'Greece', ('Italy', 'Egypt', 'China')),
    ('At what temperature does pure water freeze?', '0 °C', ('10 °C', '32 °C', '100 °C')),
    ('At what temperature does pure water boil at sea level?', '100 °C', ('90 °C', '0 °C', '212 °C')),
    ('Which planet is closest to the Sun?', 'Mercury', ('Venus', 'Earth', 'Mars')),
    ('Which is the largest planet in the solar system?', 'Jupiter', ('Saturn', 'Neptune', 'Earth')),
    ('How many planets orbit the Sun?', '8', ('9', '7', '10')),
    ('What do plants take in from the air for photosynthesis?', 'Carbon dioxide', ('Oxygen', 'Nitrogen', 'Hydrogen')),
    ('What gas do plants release in photosynthesis?', 'Oxygen', ('Carbon dioxide', 'Nitrogen', 'Helium')),
    ('How many legs does an insect have?', '6', ('4', '8', '10')),
    ('How many legs does a spider have?', '8', ('6', '10', '4')),
    ('About how many bones are in an adult human skeleton?', '206', ('106', '306', '80')),
    ('How many chambers does a human heart have?', '4', ('2', '3', '6')),
    ('Which organ pumps blood around the body?', 'Heart', ('Lungs', 'Liver', 'Stomach')),
    ('What is the chemical formula for water?', 'H2O', ('CO2', 'O2', 'NaCl')),
    ('What is the chemical formula for carbon dioxide?', 'CO2', ('H2O', 'O2', 'N2')),
    ('A cell, wires and a bulb joined in a complete loop make what?', 'A circuit', ('A magnet', 'A fossil', 'A habitat')),
    ('Which force pulls objects toward Earth?', 'Gravity', ('Friction', 'Magnetism', 'Electricity')),
    ('Which state of matter has a fixed shape and a fixed volume?', 'Solid', ('Liquid', 'Gas', 'Plasma')),
    ('Ice is the solid form of what?', 'Water', ('Oxygen', 'Salt', 'Iron')),
    ('What is a habitat?', 'The place where a living thing lives', ('A type of rock', 'A unit of time', 'A kind of cloud')),
    ('Animals with a backbone are called what?', 'Vertebrates', ('Insects', 'Fungi', 'Minerals')),
    ('In a food chain, green plants are usually what?', 'Producers', ('Predators', 'Decomposers', 'Parasites')),
    ('About how many days does Earth take to orbit the Sun?', '365', ('30', '24', '7')),
    ('Why does Earth have day and night?', 'Earth rotates', ('The Sun orbits Earth', 'The Moon blocks the Sun every night', 'Earth stops moving')),
    ('A magnet attracts which of these?', 'Iron', ('Wood', 'Plastic', 'Glass')),
    ('Sound travels as what?', 'Waves', ('Light', 'Rocks', 'Seeds')),
    ('What is friction?', 'A force that slows sliding objects', ('A type of cloud', 'A planet', 'A bone')),
    ('Evaporation turns liquid water into what?', 'Water vapour', ('Ice', 'Rock', 'Salt')),
    ('Which is the correct Australian spelling of the one you like best?', 'favourite', ('favorite', 'favouritte', 'favorit')),
    ('Which is the correct Australian spelling of red, blue and green as a group?', 'colour', ('color', 'colur', 'coulor')),
    ('Which is the correct Australian spelling of the person who lives next door?', 'neighbour', ('neighbor', 'neibour', 'nieghbour')),
    ('Which spelling correctly means “for the reason that”?', 'because', ('becuase', 'becaus', 'beacuse')),
    ('Which spelling means “apart” or “not joined”?', 'separate', ('seperate', 'separete', 'seprate')),
    ('Which spelling means “for sure”?', 'definitely', ('definately', 'definatly', 'definiteley')),
    ('Which spelling means “needed”?', 'necessary', ('neccessary', 'necesary', 'neccesary')),
    ('Which spelling means “to be given something”?', 'receive', ('recieve', 'receve', 'recive')),
    ('Which spelling is the place where books are borrowed?', 'library', ('libary', 'librery', 'liberry')),
    ('Which spelling means “not the same”?', 'different', ('diffrent', 'diferent', 'diferrent')),
    ('Which spelling means “from one side to the other”?', 'through', ('thru', 'throug', 'thorugh')),
    ('Which spelling means “what you know”?', 'knowledge', ('knowlege', 'knoledge', 'nowledge')),
    ('Which spelling is land with water all around it?', 'island', ('iland', 'iseland', 'islend')),
    ('Which spelling is the second month of the year?', 'February', ('Febuary', 'Feburary', 'Februry')),
    ('Which spelling is the day after Tuesday?', 'Wednesday', ('Wensday', 'Wedensday', 'Wendesday')),
    ('Which spelling means “very pleasing to look at”?', 'beautiful', ('beautifull', 'beatiful', 'beutiful')),
    ('Which spelling is a person you like and trust?', 'friend', ('freind', 'frend', 'friand')),
    ('Which spelling means “as much as you need”?', 'enough', ('enoug', 'enuff', 'enogh')),
    ('Which spelling is a reply to a question?', 'answer', ('anser', 'answere', 'anwser')),
    ('Which is the Australian spelling of the unit equal to 100 centimetres?', 'metre', ('meter', 'meeter', 'metere')),
    ('Which is the Australian spelling for decorative items worn on the body?', 'jewellery', ('jewelry', 'jewelery', 'jewellry')),
    ('Which is the usual Australian spelling of the colour between black and white?', 'grey', ('gray', 'graey', 'greay')),
    ('Which is the Australian spelling for the rubber ring on a car wheel?', 'tyre', ('tire', 'tyer', 'tier')),
    ('Which word means very large?', 'enormous', ('tiny', 'scarce', 'brief')),
    ('Which word means hard to find?', 'scarce', ('enormous', 'generous', 'fragile')),
    ('Which word means very old?', 'ancient', ('modern', 'brief', 'future')),
    ('Which word means short in time?', 'brief', ('ancient', 'enormous', 'cautious')),
    ('Which word means careful?', 'cautious', ('careless', 'generous', 'fragile')),
    ('Which word means happy to give or share?', 'generous', ('scarce', 'brief', 'ancient')),
    ('Which word means easily broken?', 'fragile', ('enormous', 'cautious', 'ancient')),
    ('Which word means a quick look?', 'glance', ('stare', 'habitat', 'predict')),
    ('Which word means to say what might happen next?', 'predict', ('glance', 'ignore', 'forget')),
    ('How many minutes are in one hour?', '60', ('100', '24', '12')),
    ('How many hours are in one day?', '24', ('12', '60', '48')),
    ('How many days are in a fortnight?', '14', ('7', '10', '12')),
    ('How many centimetres are in a metre?', '100', ('10', '1000', '12')),
    ('How many metres are in a kilometre?', '1000', ('100', '60', '10')),
    ('How many millilitres are in a litre?', '1000', ('100', '10', '60')),
    ('How many grams are in a kilogram?', '1000', ('100', '10', '500')),
    ('What percent is Australia’s GST?', '10%', ('5%', '15%', '20%')),
    ('How many sides does a hexagon have?', '6', ('5', '8', '7')),
    ('How many degrees are in a right angle?', '90', ('45', '180', '60')),
    ('How many degrees do the angles inside a triangle add up to?', '180', ('90', '360', '270')),
    ('Which month has 28 days in a common year?', 'February', ('April', 'June', 'September')),
    ('About how many weeks are in a year?', '52', ('12', '48', '60')),
    ('Which of these is a prime number?', '29', ('21', '27', '33')),
    ('What is the value of the 7 in 3,742?', '700', ('70', '7', '7,000')),
    ('What is 4,650 rounded to the nearest thousand?', '5,000', ('4,000', '4,600', '4,700')),
    ('Which of these numbers is a multiple of both 4 and 6?', '24', ('16', '18', '22')),
    ('What is the next number in the pattern 4, 8, 12, 16?', '20', ('18', '24', '14')),
)


def _knowledge():
    return [_question(prompt, answer, wrongs) for prompt, answer, wrongs in _KNOWLEDGE]


def build_challenge_questions():
    questions = []
    questions.extend(_times_tables())
    questions.extend(_fractions())
    questions.extend(_percentages())
    questions.extend(_decimals())
    questions.extend(_word_problems())
    questions.extend(_knowledge())
    seen = set()
    for item in questions:
        if item['question'] in seen:
            raise ValueError('Duplicate question: ' + item['question'])
        seen.add(item['question'])
        if item['answer'] not in item['choices']:
            raise ValueError('Bad answer: ' + item['question'])
    return questions


challenge_questions = build_challenge_questions()
