// Quiz modal logic for bonus points after all chores are completed
// Requires quiz_questions to be available globally (imported from backend or as a static file)

const quizQuestionQueues = {};
const lastQuestionIdByPool = {};

function shuffleArray(items) {
  const shuffled = [...items];
  for (let i = shuffled.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1));
    [shuffled[i], shuffled[j]] = [shuffled[j], shuffled[i]];
  }
  return shuffled;
}

function sameOrder(left, right) {
  if (left.length !== right.length) return false;
  for (let i = 0; i < left.length; i += 1) {
    if (left[i] !== right[i]) return false;
  }
  return true;
}

function safeQuizMediaUrl(value) {
  const text = String(value || '').trim();
  if (!text || /[\s"'<>]/.test(text)) return '';
  const lower = text.toLowerCase();
  if (lower.startsWith('javascript:') || lower.startsWith('data:')) return '';
  if (text.startsWith('/') && !text.startsWith('//')) return text;
  try {
    const url = new URL(text, window.location.origin);
    if (url.protocol === 'http:' || url.protocol === 'https:') return url.href;
  } catch (e) {
    return '';
  }
  return '';
}

function shuffledDifferentFromOriginal(items) {
  if (!Array.isArray(items)) return [];
  if (items.length < 2) return [...items];

  const shuffled = shuffleArray(items);
  if (sameOrder(shuffled, items)) {
    [shuffled[0], shuffled[1]] = [shuffled[1], shuffled[0]];
  }
  return shuffled;
}

function getNextQuestionFromPool(poolKey, questions) {
  if (!questions.length) return null;

  const questionIds = questions.map(q => q.__quizId);
  let queue = quizQuestionQueues[poolKey] || [];

  // Rebuild queue when exhausted or stale, and avoid repeating the previous question first.
  if (!queue.length || queue.some(id => !questionIds.includes(id))) {
    queue = shuffleArray(questionIds);
    const lastQuestionId = lastQuestionIdByPool[poolKey];
    if (queue.length > 1 && queue[0] === lastQuestionId) {
      [queue[0], queue[1]] = [queue[1], queue[0]];
    }
  }

  const nextQuestionId = queue.shift();
  quizQuestionQueues[poolKey] = queue;
  lastQuestionIdByPool[poolKey] = nextQuestionId;
  return questions.find(q => q.__quizId === nextQuestionId) || questions[0];
}

// Ages 10 and up get the Year 4/5 challenge bank. A younger child, including
// a 5-year-old, keeps the easier set. Four and under stay on the animal sounds.
function questionsForAge(allQuestions, age) {
  const questions = Array.isArray(allQuestions) ? allQuestions : [];
  const ageNumber = Number(age);
  let poolKey = 'complex';
  let selected = questions.filter(function (question) {
    return question.difficulty === 'complex';
  });
  if (Number.isFinite(ageNumber) && ageNumber >= 10) {
    poolKey = 'challenge';
    selected = questions.filter(function (question) {
      return question.difficulty === 'challenge';
    });
  } else if (Number.isFinite(ageNumber) && ageNumber <= 4) {
    poolKey = 'easy';
    selected = questions.filter(function (question) {
      return question.difficulty === 'easy';
    });
  }
  if (!selected.length) {
    selected = questions.filter(function (question) {
      return question.difficulty !== 'challenge';
    });
    poolKey = selected.length ? 'fallback' : 'all';
    if (!selected.length) selected = questions.slice();
  }
  return { poolKey: poolKey, questions: selected };
}

function showQuizModal(personId, onResult) {
  // Each person who finishes their chores gets their own quiz.
  // A page-wide "already shown" flag used to skip everyone after the first person.
  const leftoverModal = document.getElementById('quiz-modal');
  if (leftoverModal) leftoverModal.remove();

  const allQuestions = Array.isArray(window.quiz_questions) ? window.quiz_questions : [];
  const questionsWithIds = allQuestions.map((question, index) => ({
    ...question,
    __quizId: index
  }));

  const storedAge = window.person_ages && personId != null
    ? window.person_ages[personId]
    : undefined;
  const ageBand = questionsForAge(questionsWithIds, storedAge);
  let questionsToUse = ageBand.questions;
  let poolKey = ageBand.poolKey;

  // An empty bank is reported so the celebration can say so, instead of
  // closing as if the person had skipped.
  if (!questionsToUse.length) {
    onResult(false, true, 'unavailable');
    return;
  }
    
  // Pick the next question from a shuffled non-repeating queue.
  const question = getNextQuestionFromPool(poolKey, questionsToUse);
    const modal = document.createElement('div');
    modal.id = 'quiz-modal';
    modal.style = 'position:fixed;top:0;left:0;width:100vw;height:100vh;background:rgba(0,0,0,0.8);z-index:10001;display:flex;align-items:center;justify-content:center;';
    modal.innerHTML = `
      <div style="background:#fff;color:#222;padding:2em 2em 1.5em 2em;border-radius:18px;max-width:400px;width:90%;text-align:center;position:relative;box-shadow:0 8px 32px rgba(0,0,0,0.25);">
        <h2 style="color:#4CAF50;font-size:1.4em;margin-bottom:1em;">Quiz Time! <span style='font-size:1.2em;'>🧠</span></h2>
        <div id="quiz-question" style="margin-bottom:1em;font-size:1.1em;"></div>
        <div id="quiz-media" style="margin-bottom:1em;"></div>
        <div id="quiz-choices" style="display:flex;flex-direction:column;gap:0.7em;"></div>
        <button id="quiz-skip" style="margin-top:1.2em;background:#eee;color:#222;border:none;min-height:44px;padding:0.7em 1.5em;border-radius:8px;cursor:pointer;font-weight:600;">Skip (smaller bonus)</button>
      </div>
    `;
    document.body.appendChild(modal);
    // Fill in question
    document.getElementById('quiz-question').textContent = question.question;
    // Media. Build the image in the DOM so a question path cannot break out of the tag.
    const mediaDiv = document.getElementById('quiz-media');
    const mediaUrl = safeQuizMediaUrl(question.image || question.sound);
    if (question.type === 'animal_image' || question.type === 'landmark') {
        if (mediaUrl) {
            const img = document.createElement('img');
            img.src = mediaUrl;
            img.alt = 'quiz';
            img.style.maxWidth = '180px';
            img.style.borderRadius = '12px';
            img.style.boxShadow = '0 2px 8px #bbb';
            mediaDiv.appendChild(img);
        }
    } else if (question.type === 'animal_sound') {
        // Custom big play button, no duration/volume
        mediaDiv.innerHTML = `
          <button id="quiz-big-play" style="display:flex;align-items:center;justify-content:center;width:90px;height:90px;background:#4CAF50;border:none;border-radius:50%;box-shadow:0 2px 8px #bbb;cursor:pointer;margin:0 auto 18px auto;">
            <svg width="48" height="48" viewBox="0 0 48 48"><circle cx="24" cy="24" r="24" fill="#4CAF50"/><polygon points="18,14 36,24 18,34" fill="#fff"/></svg>
          </button>
        `;
        const playBtn = mediaDiv.querySelector('#quiz-big-play');
        let audio = new Audio(mediaUrl || '');
        playBtn.onclick = () => {
            audio.currentTime = 0;
            audio.play();
        };
    } else {
        mediaDiv.innerHTML = '';
    }
  // Choices
  const choicesDiv = document.getElementById('quiz-choices');
  const choices = shuffledDifferentFromOriginal(question.choices);
  if (question.type === 'animal_sound') {
    choicesDiv.style.flexDirection = 'row';
    choicesDiv.style.justifyContent = 'center';
    choicesDiv.style.gap = '1em';
    choices.forEach(choice => {
      const btn = document.createElement('button');
      btn.style = 'background:none;border:none;padding:0;cursor:pointer;';
      btn.onclick = () => {
        document.body.removeChild(modal);
        onResult(choice === question.answer);
      };
      const img = document.createElement('img');
      img.src = safeQuizMediaUrl(choice);
      img.alt = 'animal';
      img.style = 'width:90px;height:90px;object-fit:cover;border-radius:16px;box-shadow:0 2px 8px #bbb;transition:transform 0.1s;';
      img.onmouseover = () => { img.style.transform = 'scale(1.08)'; };
      img.onmouseout = () => { img.style.transform = 'scale(1)'; };
      btn.appendChild(img);
      choicesDiv.appendChild(btn);
    });
  } else {
    choices.forEach(choice => {
      const btn = document.createElement('button');
      btn.textContent = choice;
      btn.style = 'background:#4CAF50;color:#fff;border:none;min-height:44px;padding:0.7em 1.5em;border-radius:8px;cursor:pointer;font-weight:600;';
      btn.onclick = () => {
        document.body.removeChild(modal);
        onResult(choice === question.answer);
      };
      choicesDiv.appendChild(btn);
    });
  }
    // Skip — requires deliberate hold to prevent accidental dismissal
    const skipBtn = document.getElementById('quiz-skip');
    skipBtn.textContent = 'Skip (hold 2s for smaller bonus)';
    let skipTimer = null;
    let skipProgress = null;

    skipBtn.addEventListener('pointerdown', function() {
        skipBtn.style.transition = 'background 2s linear';
        skipBtn.style.background = '#f59e0b';
        skipTimer = setTimeout(function() {
            document.body.removeChild(modal);
            onResult(false, true);
        }, 2000);
    });
    skipBtn.addEventListener('pointerup', function() {
        clearTimeout(skipTimer);
        skipBtn.style.transition = 'background 0.2s';
        skipBtn.style.background = '#eee';
    });
    skipBtn.addEventListener('pointerleave', function() {
        clearTimeout(skipTimer);
        skipBtn.style.transition = 'background 0.2s';
        skipBtn.style.background = '#eee';
    });
}

if (typeof module === 'object' && module.exports) {
  module.exports = { showQuizModal, questionsForAge };
}
