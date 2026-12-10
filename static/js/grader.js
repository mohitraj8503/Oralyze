/**
 * Oralyze key-concept grader (Browser Runtime)
 * Keeps deterministic browser grading aligned with services/granite.py `_keyword_grade`
 */
(function() {
  const FILLERS = ['um', 'uh', 'like', 'actually', 'basically', 'you know', 'sort of', 'kind of'];

  const HINGLISH_MAP = {
    'इंडेक्स': 'index', 'इंडैक्स': 'index',
    'टेबल': 'table',
    'ट्री': 'tree',
    'डेडलॉक': 'deadlock',
    'क्वेरी': 'query',
    'डेटाबेस': 'database',
    'मेमोरी': 'memory',
    'प्रोसेस': 'process',
    'एल्गोरिदम': 'algorithm', 'एल्गोरिथम': 'algorithm',
    'नेटवर्क': 'network',
    'कैश': 'cache',
    'थ्रेड': 'thread',
    'सर्वर': 'server',
    'क्लाइंट': 'client',
    'डुप्लिकेट': 'duplicate',
    'डेटा': 'data',
    'कम': 'kam',
    'होता': 'hota',
    'होती': 'hoti',
    'है': 'hai',
    'हैं': 'hain',
    'एक': 'ek',
    'दूसरे': 'dusre',
    'को': 'ko',
    'निर्धारित': 'determine',
    'करता': 'karta',
    'करती': 'karti',
    'अपडेट': 'update',
    'दिक्कत': 'dikkat',
    'से': 'se',
    'बचाते': 'bachate',
    'नहीं': 'nahi',
    'नही': 'nahi',
    'नाम': 'name'
  };

  const CONCEPT_ALIASES = {
    'redundancy reduction': [
      'reduce redundancy', 'reduces redundancy', 'less duplicate data',
      'avoid duplicate data', 'avoids duplicate data', 'duplicate records are reduced',
      'duplicate data kam hota', 'data duplication kam', 'baar baar data store nahi hota'
    ],
    'functional dependency': [
      'one attribute determines another', 'attribute determines another',
      'determines other attributes', 'dependency between attributes',
      'dependencies between attributes', 'models dependencies between attributes',
      'preserves functional dependencies', 'attributes depend on each other',
      'ek attribute dusre ko determine karta'
    ],
    'anomaly prevention': [
      'prevent anomalies', 'prevents anomalies', 'avoid update anomalies',
      'avoids update anomalies', 'prevents update anomalies', 'avoids data anomalies',
      'update ki problems se bach', 'update ki dikkat se bach', 'update ki dikkat se bachate',
      'data inconsistency se bach'
    ],
    'balanced tree': ['height balanced tree', 'balanced search tree', 'tree remains balanced'],
    'logarithmic lookup': ['log n lookup', 'o log n lookup', 'logarithmic search', 'search in log time'],
    'fewer disk reads': ['reduces disk reads', 'fewer disk accesses', 'less disk i o', 'less disk io'],
    'atomicity': ['all or nothing', 'either fully commits or rolls back', 'indivisible transaction'],
    'consistency': ['valid state', 'preserves constraints', 'keeps data valid'],
    'isolation': ['transactions do not interfere', 'transactions run independently', 'concurrent transactions are isolated'],
    'durability': ['committed data persists', 'data remains saved', 'survives a crash'],
    'paging': ['memory pages', 'pages are moved', 'pages transferred'],
    'disk space': ['secondary storage', 'storage on disk', 'hard drive space']
  };
  const EXPLANATION_CUES = new Set([
    'is', 'are', 'means', 'mean', 'refers', 'describes', 'allows', 'lets', 'supports',
    'uses', 'stores', 'keeps', 'ensures', 'helps', 'prevents', 'avoids', 'reduce', 'reduces',
    'reduced', 'improves', 'provides', 'causes', 'happens', 'occurs', 'because', 'so',
    'therefore', 'when', 'which', 'can', 'works', 'makes', 'maintains', 'enables',
    'models', 'preserves', 'determines',
    'hota', 'hoti', 'hote', 'karta', 'karti', 'karte', 'matlab', 'kam', 'bachata',
    'bachati', 'bachate', 'rokta', 'rokati'
  ]);
  const NEGATION_CUES = new Set([
    'not', 'no', 'never', 'without', 'cannot', 'cant', 'dont', 'doesnt', 'isnt',
    'wasnt', 'wont', 'nahi', 'nahin', 'nhi', 'mat'
  ]);
  const CONTRADICTION_CUES = new Set(['irrelevant', 'unrelated', 'incorrect', 'wrong', 'false', 'meaningless', 'nothing']);
  const IDENTITY_STOPWORDS = new Set([
    'a', 'an', 'and', 'candidate', 'enrollment', 'number', 'please', 'registration',
    'roll', 'state', 'student', 'the', 'your', 'name', 'is', 'my', 'hai', 'hain'
  ]);
  const IDENTITY_PLACEHOLDERS = new Set([
    'anonymous', 'not', 'provided', 'unknown', 'withheld', 'unavailable', 'unspecified',
    'blank', 'missing', 'none'
  ]);

  const graderCache = new Map();

  function normalizeText(text) {
    let cleaned = (text || '').toLowerCase();
    cleaned = cleaned.replace(/\b(primary|foreign) की/g, '$1 key');
    for (const [dev, eng] of Object.entries(HINGLISH_MAP)) {
      cleaned = cleaned.replaceAll(dev, eng);
    }
    cleaned = cleaned.replaceAll('की', 'ki');
    cleaned = cleaned
      .replace(/\b(can't|cannot)\b/g, ' cannot ')
      .replace(/\b(don't|doesn't|didn't|isn't|wasn't|won't)\b/g, ' not ');
    return cleaned.replace(/[^a-z0-9\s]/g, ' ').replace(/\s+/g, ' ').trim();
  }

  function findConceptEvidence(sentence, keyPoint) {
    const tokens = normalizeText(sentence).split(' ').filter(Boolean);
    const normalizedKey = normalizeText(keyPoint);
    const phrases = [normalizedKey, ...(CONCEPT_ALIASES[normalizedKey] || []).map(normalizeText)];
    for (const phrase of phrases) {
      const phraseTokens = phrase.split(' ').filter(Boolean);
      if (!phraseTokens.length) continue;
      for (let start = 0; start <= tokens.length - phraseTokens.length; start++) {
        if (phraseTokens.every((token, offset) => tokens[start + offset] === token)) {
          return [start, start + phraseTokens.length];
        }
      }
    }
    return null;
  }

  function hasExplanatoryContext(sentence, span) {
    const tokens = normalizeText(sentence).split(' ').filter(Boolean);
    const [start, end] = span;
    return tokens.some((token, index) =>
      index >= Math.max(0, start - 4) &&
      index <= Math.min(tokens.length - 1, end + 4) &&
      EXPLANATION_CUES.has(token)
    );
  }

  function isMentionOnly(sentence, span) {
    const tokens = normalizeText(sentence).split(' ').filter(Boolean);
    const [start] = span;
    const markers = new Set(['phrase', 'phrases', 'term', 'terms', 'word', 'words', 'keyword', 'keywords', 'quoted', 'quote', 'mention', 'mentions']);
    const nearbyMention = tokens.some((token, index) => index >= Math.max(0, start - 4) && index < start && markers.has(token));
    const dismissive = new Set(['just', 'only', 'merely', 'list', 'listed', 'without']);
    return nearbyMention || (tokens.some(token => markers.has(token)) && tokens.some(token => dismissive.has(token)));
  }

  function isContradicted(sentence, span) {
    const tokens = normalizeText(sentence).split(' ').filter(Boolean);
    const [start, end] = span;
    for (let index = 0; index < tokens.length; index++) {
      if ((index >= start && index < end) || (!NEGATION_CUES.has(tokens[index]) && !CONTRADICTION_CUES.has(tokens[index]))) continue;
      if (tokens[index] === 'not' && tokens[index + 1] === 'only') continue;
      if (index >= Math.max(0, start - 4) && index <= Math.min(tokens.length - 1, end + 4)) return true;
    }
    return false;
  }

  function conceptIsSupported(transcript, keyPoint) {
    const sentences = transcript.split(/[.!?;।\n]+/).map(sentence => sentence.trim()).filter(Boolean);
    return sentences.some(sentence => {
      const span = findConceptEvidence(sentence, keyPoint);
      const oppositePresent = normalizeText(keyPoint) === 'balanced tree' && normalizeText(sentence).split(' ').includes('unbalanced');
      return span && hasExplanatoryContext(sentence, span) && !isMentionOnly(sentence, span) && !isContradicted(sentence, span) && !oppositePresent;
    });
  }

  function identityRequirements(questionText) {
    const lowered = (questionText || '').toLowerCase();
    const requirements = [];
    const asksIntro = /(introduce yourself|your background)/.test(lowered);
    if (asksIntro || /(full name|your name|state your name)/.test(lowered)) requirements.push('name');
    if (asksIntro) requirements.push('background');
    if (/(enrol{1,2}ment|registration number|student id|roll (number|no))/.test(lowered)) requirements.push('id');
    if (/(which branch|your branch)/.test(lowered)) requirements.push('branch');
    if (/(topic focus|core topic|subject focus)/.test(lowered)) requirements.push('topic');
    return requirements;
  }

  function identityDetails(transcript, requirements) {
    const details = {};
    if (requirements.includes('name')) {
      const match = transcript.match(/(?:\b(?:my name is|i am|i m|this is|mera naam)|मेरा नाम)\s+([^\s,.!?]+(?:\s+[^\s,.!?]+){0,3})/i);
      let rawName = match ? match[1].trim() : '';
      if (!rawName) {
        const directName = transcript.split(/[,;.!?।\n]|\d/, 1)[0].trim();
        const nameTokens = directName.split(/\s+/).filter(Boolean);
        if (
          nameTokens.length >= 1 &&
          nameTokens.length <= 4 &&
          nameTokens.every(token => /^[A-Z\u0900-\u097f][A-Za-z\u0900-\u097f'-]*$/.test(token)) &&
          !nameTokens.some(token => IDENTITY_STOPWORDS.has(normalizeText(token)))
        ) rawName = directName;
      }
      const nameTokens = normalizeText(rawName).split(' ').filter(token => token && !IDENTITY_STOPWORDS.has(token));
      const hindiNameWords = (rawName.match(/[\u0900-\u097f]+/g) || [])
        .filter(token => !['नाम', 'है', 'हैं', 'मेरा', 'मेरी', 'मेरे', 'मैं', 'हूँ'].includes(token));
      details.name = Boolean(
        (nameTokens.length || hindiNameWords.length) &&
        !nameTokens.some(token => IDENTITY_PLACEHOLDERS.has(token))
      );
    }
    if (requirements.includes('id')) {
      const idLabel = transcript.match(/\b(?:enrol{1,2}ment|registration|student id|roll(?: number| no)?)\b([^.!?।\n]{0,40})/i);
      const idValue = idLabel && idLabel[1].match(/\b[A-Za-z]{0,6}\d[A-Za-z0-9/-]*\b/);
      const idPrefix = idLabel && idValue ? normalizeText(idLabel[1].slice(0, idValue.index)) : '';
      details.id = Boolean(
        idValue &&
        !idPrefix.split(' ').some(token => NEGATION_CUES.has(token) || IDENTITY_PLACEHOLDERS.has(token))
      );
    }
    if (requirements.includes('branch')) {
      const branchMatch = transcript.match(/\b(?:my )?branch\s+(?:is|was|in|:)\s*([A-Za-z][A-Za-z &-]{1,40})/i);
      const branchValue = branchMatch ? normalizeText(branchMatch[1]) : '';
      details.branch = Boolean(
        branchValue &&
        !branchValue.split(' ').some(token => NEGATION_CUES.has(token) || IDENTITY_PLACEHOLDERS.has(token))
      );
    }
    if (requirements.includes('topic')) {
      const topicMatch = transcript.match(/\b(?:topic focus|core topic|subject focus)\s*(?:is|on|about|for|:)?\s*([A-Za-z][A-Za-z0-9 &+.-]{1,50})/i);
      const topicValue = topicMatch ? normalizeText(topicMatch[1]) : '';
      details.topic = Boolean(
        topicValue &&
        !topicValue.split(' ').some(token => NEGATION_CUES.has(token) || IDENTITY_PLACEHOLDERS.has(token))
      );
    }
    if (requirements.includes('background')) {
      details.background = /\b(?:my background|my experience)\s+(?:is|includes|in)\s+\S+|\b(?:i study|i studied|i work|i worked|i am studying|i am working|currently (?:a|an)|student at|graduate of)\s+\S+/i.test(transcript);
    }
    return details;
  }

  function identityGrade(question, transcript, keyPoints) {
    const requirements = identityRequirements(String(question.text || ''));
    if (!requirements.length) return null;
    const details = identityDetails(transcript, requirements);
    const present = requirements.filter(field => details[field]);
    const missingFields = requirements.filter(field => !details[field]);
    const correctPoints = [];
    const missingPoints = [];
    for (const point of keyPoints) {
      const pointTokens = new Set(normalizeText(point).split(' ').filter(Boolean));
      const field = requirements.find(name =>
        pointTokens.has(name) ||
        (name === 'name' && pointTokens.has('identity')) ||
        (name === 'id' && ['enrollment', 'registration', 'roll'].some(term => pointTokens.has(term))) ||
        (name === 'topic' && pointTokens.has('scope')) ||
        (name === 'background' && pointTokens.has('background'))
      );
      if (field && details[field]) correctPoints.push(point);
      else missingPoints.push(point);
    }

    const score = Math.round((8 * present.length / requirements.length) * 10) / 10;
    let verdict = 'wrong';
    let feedback = `The requested identity details were not provided: ${missingFields.join(', ')}.`;
    if (present.length === requirements.length) {
      verdict = 'correct';
      feedback = 'Identity details recorded.';
    } else if (present.length) {
      verdict = 'partial';
      feedback = `Recorded: ${present.join(', ')}. Still needed: ${missingFields.join(', ')}.`;
    }
    return {
      score,
      verdict,
      no_answer: false,
      source: 'identity',
      correct_points: correctPoints,
      missing_points: missingPoints,
      feedback,
      ideal_answer: ''
    };
  }

  function gradeAnswer(question, transcript, language = 'en') {
    if (!question) {
      throw new Error("GradeAnswer requires a valid question object.");
    }
    const rawTranscript = (transcript || '').trim();
    const clean = normalizeText(rawTranscript);
    const words = clean ? clean.split(' ') : [];
    const keyPoints = (question.key_points || []).map(kp => (kp || '').trim()).filter(Boolean);
    const qid = String(question.id || question.qid || '');

    // Check cache
    const cacheKey = JSON.stringify([qid, question.text || '', keyPoints, clean, language]);
    if (graderCache.has(cacheKey)) {
      return graderCache.get(cacheKey);
    }

    // Only a truly empty transcript is 'no_answer'. A short but real answer must be graded.
    if (words.length < 2) {
      const noAnsResult = {
        score: 0.0,
        verdict: 'no_answer',
        no_answer: true,
        source: 'heuristic',
        correct_points: [],
        missing_points: keyPoints,
        feedback: 'We could not hear an answer — record again or type it',
        ideal_answer: keyPoints.length ? keyPoints.join('. ') + '.' : 'A comprehensive technical explanation covering key principles.'
      };
      graderCache.set(cacheKey, noAnsResult);
      return noAnsResult;
    }

    const identityResult = identityGrade(question, rawTranscript, keyPoints);
    if (identityResult) {
      graderCache.set(cacheKey, identityResult);
      return identityResult;
    }

    const correctPoints = [];
    const missingPoints = [];
    for (const kp of keyPoints) {
      if (conceptIsSupported(rawTranscript, kp)) correctPoints.push(kp);
      else missingPoints.push(kp);
    }

    const totalPts = Math.max(keyPoints.length, 1);
    const matchedRatio = correctPoints.length / totalPts;
    const score = Math.round(matchedRatio * 100) / 10;
    let verdict = 'wrong';
    if (score >= 7.0) {
      verdict = 'correct';
    } else if (correctPoints.length > 0) verdict = 'partial';

    let feedback = '';
    if (verdict === 'correct') {
      feedback = `You addressed the key concepts: ${correctPoints.join(', ')}.`;
    } else if (verdict === 'partial') {
      feedback = `You demonstrated some relevant understanding of: ${correctPoints.join(', ')}. Missing key concepts: ${missingPoints.join(', ')}.`;
    } else {
      feedback = `The answer did not demonstrate the required concepts. Missing key concepts: ${missingPoints.join(', ')}.`;
    }

    const idealAnswer = keyPoints.length ? keyPoints.join('. ') + '.' : 'A comprehensive technical explanation covering key principles.';

    const result = {
      score,
      verdict,
      source: 'keyword',
      correct_points: correctPoints,
      missing_points: missingPoints,
      feedback,
      ideal_answer: idealAnswer
    };

    graderCache.set(cacheKey, result);
    return result;
  }

  function calculateDeliveryScore(wordTimestamps, durationSeconds) {
    if (!wordTimestamps || wordTimestamps.length === 0) {
      return {
        delivery_score: 50,
        wpm: 120,
        filler_ratio: 0,
        filler_count: 0,
        pause_count: 0,
        pace_label: 'moderate'
      };
    }

    const totalWords = wordTimestamps.length;
    const duration = Math.max(durationSeconds || 1, 1);
    const wpm = Math.round((totalWords / duration) * 60);

    let fillerCount = 0;
    for (const item of wordTimestamps) {
      const w = normalizeText(item.word || item);
      if (FILLERS.includes(w)) fillerCount++;
    }
    const fillerRatio = Math.round((fillerCount / Math.max(totalWords, 1)) * 100);

    let pauseCount = 0;
    for (let i = 1; i < wordTimestamps.length; i++) {
      const prevEnd = wordTimestamps[i-1].end;
      const currStart = wordTimestamps[i].start;
      if (prevEnd !== undefined && currStart !== undefined && (currStart - prevEnd) > 0.8) {
        pauseCount++;
      }
    }

    // Pace penalty (ideal 110-165 wpm)
    let paceScore = 100;
    if (wpm < 110) paceScore = Math.max(40, 100 - (110 - wpm) * 0.8);
    else if (wpm > 165) paceScore = Math.max(40, 100 - (wpm - 165) * 0.8);

    const fillerScore = Math.max(30, 100 - (fillerRatio * 6));
    const pauseScore = Math.max(40, 100 - (pauseCount * 8));

    const deliveryScore = Math.round((paceScore * 0.4) + (fillerScore * 0.35) + (pauseScore * 0.25));

    let paceLabel = 'moderate';
    if (wpm < 110) paceLabel = 'hesitant';
    else if (wpm > 165) paceLabel = 'rapid';

    return {
      delivery_score: Math.min(Math.max(deliveryScore, 10), 99),
      wpm,
      filler_ratio: fillerRatio,
      filler_count: fillerCount,
      pause_count: pauseCount,
      pace_label: paceLabel
    };
  }

  function detectScriptedResponse(transcript, latencySec = 0, wordCount = 0) {
    const raw = (transcript || '').trim();
    const words = raw.split(/\s+/).filter(Boolean);
    const totalWords = wordCount > 0 ? wordCount : words.length;

    if (totalWords < 5) {
      return {
        is_suspect: false,
        riskLevel: 'CLEAN',
        riskScore: 0,
        reasons: [],
        suggests_probe: false,
        lexical_density: 0.0
      };
    }

    const reasons = [];
    let riskScore = 0;

    // 1. Prompt-typing latency hesitation before instant recital
    if (latencySec >= 4.8 && latencySec <= 9.2 && totalWords >= 15) {
      riskScore += 40;
      reasons.push(`Prompt-typing delay detected (${latencySec.toFixed(1)}s hesitation before fluent recital)`);
    }

    // 2. Formal written/textbook script markers
    const scriptMarkers = [
      "furthermore", "moreover", "in conclusion", "to summarize", "crucial aspect",
      "it is essential to note", "firstly", "secondly", "subsequently", "delve into",
      "in summary", "pivotal role", "seamlessly", "testament to"
    ];
    const textLow = raw.toLowerCase();
    const matched = scriptMarkers.filter(m => textLow.includes(m));
    if (matched.length > 0) {
      riskScore += Math.min(matched.length * 20, 45);
      reasons.push(`Formal written-script markers detected (${matched.slice(0, 3).join(', ')})`);
    }

    // 3. Polysyllabic lexical density
    const longWords = words.filter(w => w.length >= 8);
    const lexicalDensity = Math.round((longWords.length / Math.max(totalWords, 1)) * 100) / 100;
    if (lexicalDensity >= 0.30 && totalWords >= 20) {
      riskScore += 25;
      reasons.push(`High written lexical density (${Math.round(lexicalDensity * 100)}% polysyllabic tokens)`);
    }

    let riskLevel = 'CLEAN';
    if (riskScore >= 60) riskLevel = 'HIGH';
    else if (riskScore >= 30) riskLevel = 'MEDIUM';
    else if (riskScore >= 15) riskLevel = 'LOW';

    const isSuspect = riskLevel === 'HIGH' || riskLevel === 'MEDIUM';

    return {
      is_suspect: isSuspect,
      riskLevel: riskLevel,
      riskScore: riskScore,
      reasons: reasons,
      suggests_probe: isSuspect || riskScore >= 25,
      lexical_density: lexicalDensity
    };
  }

  function generateAdaptiveProbe(prevQuestion, prevAnswer, topic = '', reason = 'deepen') {
    const ansLow = (prevAnswer || '').toLowerCase();
    let text = "You noted that key concept—what is a specific edge-case scenario where that mechanism would fail?";
    let keyPoints = ["edge case limitation", "failure mode", "alternative approach"];

    if (ansLow.includes('index') || ansLow.includes('b+') || ansLow.includes('b tree') || ansLow.includes('clustered')) {
      text = "You mentioned using an index there—what happens to write throughput and page splits when inserting 10,000 rows per second?";
      keyPoints = ["write latency penalty", "page splits", "index maintenance overhead"];
    } else if (ansLow.includes('acid') || ansLow.includes('transaction') || ansLow.includes('isolation')) {
      text = "Under high concurrent load, what specific isolation anomaly could still occur with that setup?";
      keyPoints = ["phantom read", "dirty read", "locking overhead", "serializability"];
    } else if (ansLow.includes('deadlock') || ansLow.includes('semaphore') || ansLow.includes('mutex')) {
      text = "How would you prevent circular wait dynamically in code without locking every resource upfront?";
      keyPoints = ["resource ordering", "lock timeout", "banker's algorithm", "try-lock"];
    } else if (ansLow.includes('tcp') || ansLow.includes('udp') || ansLow.includes('handshake')) {
      text = "If packet loss suddenly increases to 20%, how does the congestion window scale down?";
      keyPoints = ["slow start", "additive decrease", "retransmission timeout", "throughput drop"];
    } else if (ansLow.includes('bfs') || ansLow.includes('dfs') || ansLow.includes('tree') || ansLow.includes('graph')) {
      text = "If the graph contains cycles or deep paths, how does memory consumption compare between BFS and DFS?";
      keyPoints = ["call stack overflow in DFS", "queue memory in wide BFS", "visited set"];
    } else if (reason === 'script_check') {
      text = "Can you briefly walk me through a real project or situation where you had to debug that exact trade-off?";
      keyPoints = ["personal implementation experience", "trade-off explanation", "practical troubleshooting"];
    }

    return {
      id: `probe_${Date.now() % 100000}`,
      text: text,
      type: "FOLLOW-UP",
      bloom: "analyse",
      key_points: keyPoints,
      ideal_seconds: 35,
      probe_reason: reason
    };
  }

  function calculateCompetencies(contentScore, deliveryScore, correctPointsCount, pauseCount) {
    const conceptDepth = Math.round(Math.min(100, (contentScore || 0) * 10));
    const clarity = Math.round(deliveryScore || 0);
    const reasoning = Math.round(Math.min(100, ((correctPointsCount || 0) * 25) + ((contentScore || 0) * 5)));
    const confidence = Math.round(Math.max(30, Math.min(100, (deliveryScore || 0) - ((pauseCount || 0) * 3.5))));

    return {
      concept_depth: conceptDepth,
      clarity: clarity,
      reasoning: reasoning,
      confidence: confidence
    };
  }

  window.OralyzeGrader = {
    gradeAnswer,
    calculateDeliveryScore,
    detectScriptedResponse,
    generateAdaptiveProbe,
    calculateCompetencies
  };
})();
