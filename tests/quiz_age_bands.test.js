const assert = require('assert');
const quiz = require('../static/js/quiz.js');

const bank = [
    { question: 'sound', difficulty: 'easy' },
    { question: 'picture', difficulty: 'complex' },
    { question: 'hard', difficulty: 'challenge' },
];

const five = quiz.questionsForAge(bank, 5);
assert.deepStrictEqual(five.questions.map(q => q.question), ['picture']);
assert.strictEqual(five.poolKey, 'complex');

const ten = quiz.questionsForAge(bank, 10);
assert.deepStrictEqual(ten.questions.map(q => q.question), ['hard']);
assert.strictEqual(ten.poolKey, 'challenge');

const four = quiz.questionsForAge(bank, 4);
assert.deepStrictEqual(four.questions.map(q => q.question), ['sound']);
assert.strictEqual(four.poolKey, 'easy');

const eleven = quiz.questionsForAge(bank, '11');
assert.strictEqual(eleven.poolKey, 'challenge');
