const $ = id => document.getElementById(id);
const LAYERS = ['melody', 'chords', 'bass', 'drums'];
const IDEAS = ['Rainy lofi for studying', 'Dark synthwave at 110 bpm', 'Happy 8-bit game level', 'Dreamy ambient, no melody', 'Epic film score in D minor'];
const audio = $('audio');
let track = null, plan = null, notes = [], drawn = null, busy = false, openCount = 0;

async function api(path, method = 'GET', body) {
  let r;
  try {
    r = await fetch('/api' + path, {method, headers: body && {'Content-Type': 'application/json'}, body: body && JSON.stringify(body)});
  } catch { throw new Error('Loomtone is not running. Start it again, then retry.'); }
  if (r.status === 204) return null;
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = data.detail;
    throw new Error(typeof d === 'string' ? d : d?.[0]?.msg?.replace(/^Value error, /, '') || 'Something went wrong. Try again.');
  }
  return data;
}
const say = (text = '', bad = false) => { $('message').textContent = text; $('message').classList.toggle('bad', bad); };
const time = s => { s = Math.max(0, Math.floor(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };

const dirty = () => !!track?.plan && JSON.stringify(plan) !== JSON.stringify(track.plan);
function refreshButtons() {
  for (const id of ['weave', 'cloud', 'draft', 'record', 're-edit']) $(id).disabled = busy;
  $('apply').disabled = busy || !dirty();
}
async function work(text, job) {
  if (busy) return;
  busy = true; refreshButtons(); say(text);
  try { say(await job() || ''); } catch (e) { say(e.message, true); }
  busy = false; refreshButtons();
}

/* The loom: sections across, threads down. Each cell draws its own notes. */
function drawLoom() {
  const loom = $('loom');
  loom.replaceChildren();
  if (!plan) return;
  loom.style.gridTemplateColumns = `132px ${plan.sections.map(s => `minmax(108px,${s.bars}fr)`).join(' ')}`;
  loom.style.minWidth = `${132 + 108 * plan.sections.length}px`;
  loom.append(el('div'));
  plan.sections.forEach((s, i) => {
    const step = (by, label) => {
      const b = el('button', {type: 'button', textContent: by > 0 ? '+' : '−', disabled: s.bars + by < 1 || s.bars + by > 32});
      b.setAttribute('aria-label', `${label} ${s.name}, section ${i + 1}, by one bar`);
      b.onclick = () => { s.bars += by; changed(); };
      return b;
    };
    loom.append(el('div', {className: 'head'}, el('span', {textContent: s.name, title: s.name}), step(-1, 'Shorten'), String(s.bars), step(1, 'Lengthen')));
  });
  const starts = []; let beat = 0;
  for (const s of drawn.sections) { starts.push(beat); beat += s.bars * 4; }
  for (const layer of LAYERS) {
    const again = el('button', {type: 'button', textContent: 'New take', title: `Rewrite only the ${layer}`});
    again.setAttribute('aria-label', `New take of the ${layer}`);
    again.onclick = () => { plan.takes[layer] = (plan.takes[layer] || 0) + 1; apply(`Rewriting the ${layer}…`); };
    loom.append(el('div', {className: 'thread', style: `color:var(--${layer})`}, layer[0].toUpperCase() + layer.slice(1), again));
    const mine = notes.filter(n => n[0] === layer);
    const low = Math.min(...mine.map(n => n[3])), high = Math.max(...mine.map(n => n[3]));
    plan.sections.forEach((s, i) => {
      const on = s.layers.includes(layer);
      const cell = el('button', {type: 'button', className: 'cell', style: `--c:var(--${layer})`});
      cell.setAttribute('aria-pressed', on);
      cell.setAttribute('aria-label', `${layer} in ${s.name}, section ${i + 1}`);
      cell.onclick = () => {
        s.layers = on ? s.layers.filter(l => l !== layer) : [...s.layers, layer];
        changed();
        loom.querySelectorAll('.cell')[LAYERS.indexOf(layer) * plan.sections.length + i].focus();
      };
      const was = drawn.sections[i], span = was.bars * 4;
      const rects = mine.filter(n => n[1] >= starts[i] - .01 && n[1] < starts[i] + span - .01).map(n => {
        const y = 86 - (high > low ? (n[3] - low) / (high - low) : .5) * 76;
        return `<rect x="${(n[1] - starts[i]) / span * 1000}" y="${y}" width="${Math.max(5, n[2] / span * 1000 - 3)}" height="6"/>`;
      });
      cell.innerHTML = `<svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">${rects.join('')}</svg>`;
      loom.append(cell);
    });
  }
  loom.append(el('div', {id: 'head'}));
  moveHead();
}
function moveHead() {
  const total = audio.duration || track?.seconds || 0;
  $('clock').textContent = `${time(audio.currentTime)} / ${time(total)}`;
  $('seek').value = total ? audio.currentTime / total * 1000 : 0;
  if (track?.script) {
    const items = [...$('transcript').children];
    let now = -1;
    track.script.lines.forEach((l, i) => { if (audio.currentTime >= l.start - .05) now = i; });
    items.forEach((li, i) => li.firstChild.setAttribute('aria-current', i === now));
  }
  const head = $('head');
  if (!head || !drawn) return;
  const cells = [...$('loom').querySelectorAll('.head')];
  let bar = audio.currentTime * drawn.bpm / 240, i = 0;
  while (i < cells.length - 1 && bar >= drawn.sections[i].bars) bar -= drawn.sections[i++].bars;
  head.style.left = `${cells[i].offsetLeft + cells[i].offsetWidth * Math.min(1, bar / drawn.sections[i].bars)}px`;
}
function tick() { moveHead(); if (!audio.paused) requestAnimationFrame(tick); }

function changed() { drawLoom(); refreshButtons(); say(dirty() ? 'Changes are not in the audio yet. Apply them to hear them.' : ''); }

async function open(next, play = false) {
  const mine = ++openCount;
  const fresh = next.plan ? await api(`/tracks/${next.id}/notes`) : [];
  if (mine !== openCount) return; // a newer click won
  track = next; notes = fresh;
  drawn = next.plan; plan = next.plan && structuredClone(next.plan);
  $('empty').hidden = true; $('studio').hidden = false; $('desk').hidden = true;
  $('title').value = track.title;
  $('star').setAttribute('aria-pressed', track.starred);
  $('star').textContent = track.starred ? 'Starred' : 'Star';
  for (const id of ['loom-wrap', 'settings', 'dl-midi', 'dl-stems']) $(id).hidden = !plan;
  $('transcript').hidden = $('re-edit').hidden = !track.script;
  $('transcript').replaceChildren(...(track.script?.lines || []).map(l => {
    const b = el('button', {type: 'button'}, el('span', {textContent: time(l.start)}), el('b', {textContent: l.speaker}), l.text);
    b.onclick = () => { audio.currentTime = l.start; audio.play().catch(() => {}); };
    return el('li', {className: l.speaker}, b);
  }));
  if (plan) for (const id of ['style', 'key', 'mode', 'bpm']) $(id).value = plan[id];
  $('dl-audio').href = `/api/tracks/${track.id}/audio?download=true`;
  $('dl-midi').href = `/api/tracks/${track.id}/midi`;
  $('dl-stems').href = `/api/tracks/${track.id}/stems`;
  audio.src = `/api/tracks/${track.id}/audio`;
  drawLoom(); refreshButtons(); markCurrent();
  if (play) audio.play().catch(() => {}); // browsers may refuse to start sound; Play still works
}
const markCurrent = () => document.querySelectorAll('#tracks li[data-id]').forEach(li => li.setAttribute('aria-current', li.dataset.id === track?.id));

async function loadShelf() {
  const all = await api('/tracks');
  $('tracks').replaceChildren(...all.map(t => {
    const facts = t.plan ? `${t.plan.style}, ${t.plan.key} ${t.plan.mode}, ${t.plan.bpm} bpm, ${time(t.seconds)}` : t.script ? `podcast episode, ${time(t.seconds)}` : 'cloud render';
    const open_ = el('button', {type: 'button', className: 'open', textContent: (t.starred ? '★ ' : '') + t.title}, el('small', {textContent: facts + (t.prompt ? ` · ${t.prompt}` : '')}));
    open_.onclick = () => open(t, true).then(() => say()).catch(e => say(e.message, true));
    const del = el('button', {type: 'button', textContent: 'Delete'});
    del.setAttribute('aria-label', `Delete ${t.title}`);
    del.onclick = async () => {
      if (!confirm(`Delete "${t.title}"? This removes its audio file and cannot be undone.`)) return;
      try {
        await api(`/tracks/${t.id}`, 'DELETE');
        if (track?.id === t.id) { audio.pause(); audio.removeAttribute('src'); track = plan = drawn = null; $('studio').hidden = true; $('empty').hidden = !$('desk').hidden; }
        await loadShelf();
      } catch (e) { say(e.message, true); }
    };
    const li = el('li', {}, open_, del); li.dataset.id = t.id; return li;
  }));
  if (!all.length) $('tracks').append(el('li', {className: 'none', textContent: 'Every song and episode you make is kept here.'}));
  markCurrent();
  return all;
}

const apply = text => work(text || 'Rendering your changes…', async () => {
  const made = await api('/tracks', 'POST', {plan: {...plan, title: track.title}, prompt: track.prompt});
  await loadShelf(); await open(made, true);
  return 'Saved as a new version. The previous one is still in your tracks.';
});

$('ask').onsubmit = e => {
  e.preventDefault();
  const prompt = $('prompt').value.trim();
  if (!prompt) { say('Describe the track first, or pick one of the examples.', true); return $('prompt').focus(); }
  work('Weaving your track…', async () => {
    const got = await api('/plan', 'POST', {prompt, seconds: +$('length').value, use_ai: !$('ai-wrap').hidden && $('use-ai').checked});
    const made = await api('/tracks', 'POST', {plan: got.plan, prompt});
    await loadShelf(); await open(made, true);
    return got.note;
  });
};
$('cloud').onclick = () => {
  const prompt = $('prompt').value.trim();
  if (prompt.length < 3) return say('Describe the track first.', true);
  work('ModelsLab is rendering. This can take a few minutes.', async () => {
    const made = await api('/cloud', 'POST', {prompt});
    await loadShelf(); await open(made, true);
  });
};
$('settings').onsubmit = e => { e.preventDefault(); apply(); };
for (const id of ['style', 'key', 'mode', 'bpm']) $(id).onchange = e => { plan[id] = id === 'bpm' ? +e.target.value : e.target.value; changed(); };
async function patch(body) {
  try {
    const t = await api(`/tracks/${track.id}`, 'PATCH', body);
    track.title = t.title; track.starred = t.starred;
    $('star').setAttribute('aria-pressed', t.starred); $('star').textContent = t.starred ? 'Starred' : 'Star';
    await loadShelf();
  } catch (e) { say(e.message, true); }
}
$('title').onchange = e => { const title = e.target.value.trim(); title ? patch({title}) : e.target.value = track.title; };
$('star').onclick = () => patch({starred: !track.starred});
$('play').onclick = () => audio.paused ? audio.play().catch(() => say('This audio could not be played.', true)) : audio.pause();
audio.onplay = () => { $('play').textContent = 'Pause'; tick(); };
audio.onpause = () => { $('play').textContent = 'Play'; moveHead(); };
audio.onloadedmetadata = audio.onseeked = audio.ontimeupdate = moveHead;
$('seek').oninput = e => { if (audio.duration) audio.currentTime = e.target.value / 1000 * audio.duration; };
addEventListener('resize', moveHead);
addEventListener('keydown', e => {
  if (e.code === 'Space' && track && !e.target.closest('input,textarea,select,button,a')) { e.preventDefault(); $('play').click(); }
});

/* Podcast desk: article in, editable script, then record. */
let source = '';
const MAX_SCRIPT = 12000;
function setMode(podcast) {
  $('ask').hidden = podcast; $('read').hidden = !podcast;
  $('mode-song').setAttribute('aria-pressed', !podcast); $('mode-podcast').setAttribute('aria-pressed', podcast);
}
$('mode-song').onclick = () => { setMode(false); $('prompt').focus(); };
// An unrecorded script stays on the desk, so visiting another track never loses it.
const hasDraft = () => $('lines').children.length > 0;
const mayReplace = () => !hasDraft() || confirm('Replace the script you have not recorded yet?');
$('mode-podcast').onclick = () => {
  setMode(true);
  if (hasDraft()) { audio.pause(); $('studio').hidden = $('empty').hidden = true; $('desk').hidden = false; }
  else $('source').focus();
};
const readLines = () => [...$('lines').children].map(li => ({speaker: li.className, text: li.querySelector('textarea').value.trim()})).filter(l => l.text);
function measure() {
  const text = readLines().map(l => l.text).join(' '), words = text ? text.split(/\s+/).length : 0;
  const over = text.length > MAX_SCRIPT;
  $('ep-size').textContent = `${words} words, about ${time(words / 2.7 + 13)}.${over ? ' Too long: remove some lines before recording.' : ''}`;
  $('ep-size').parentElement.classList.toggle('over', over);
}
function addLine({speaker, text}) {
  const li = el('li', {className: speaker});
  const who = el('button', {type: 'button', className: 'who', textContent: speaker, title: 'Switch presenter'});
  who.setAttribute('aria-label', `Presenter ${speaker}. Switch`);
  who.onclick = () => { li.className = who.textContent = li.className === 'A' ? 'B' : 'A'; who.setAttribute('aria-label', `Presenter ${li.className}. Switch`); };
  const words = el('textarea', {value: text, rows: Math.min(6, Math.ceil(text.length / 95) || 1), maxLength: 2500, oninput: measure});
  words.setAttribute('aria-label', 'What the presenter says');
  const gone = el('button', {type: 'button', textContent: 'Remove', onclick: () => { li.remove(); measure(); }});
  li.append(who, words, gone); $('lines').append(li);
  return words;
}
function openDesk(script) {
  audio.pause();
  source = script.source || '';
  $('ep-title').value = script.title;
  $('lines').replaceChildren(); script.lines.forEach(addLine);
  if (script.voices) { $('voice-a').value = script.voices.A; $('voice-b').value = script.voices.B; $('ep-style').value = script.style; $('ep-bed').checked = script.bed; }
  $('studio').hidden = $('empty').hidden = true; $('desk').hidden = false;
  measure(); setMode(true);
}
$('add-line').onclick = () => { addLine({speaker: $('lines').lastElementChild?.className === 'A' ? 'B' : 'A', text: ''}).focus(); };
$('read').onsubmit = e => {
  e.preventDefault();
  const text = $('source').value.trim();
  if (text.length < 4) { say('Paste a link or some article text first.', true); return $('source').focus(); }
  if (!mayReplace()) return;
  work('Reading the article and writing a script…', async () => {
    const got = await api('/script', 'POST', {source: text, length: $('ep-length').value, use_ai: !$('ep-ai-wrap').hidden && $('ep-ai').checked});
    openDesk(got);
    return got.note;
  });
};
$('desk').onsubmit = e => {
  e.preventDefault();
  const lines = readLines();
  if (!lines.length) return say('The script is empty. Add a line first.', true);
  work('Recording the voices and mixing the music. Longer episodes can take a minute or two.', async () => {
    const made = await api('/episodes', 'POST', {title: $('ep-title').value.trim() || 'Untitled episode', lines, source, style: $('ep-style').value, bed: $('ep-bed').checked,
      voices: {A: $('voice-a').value, B: $('voice-b').value}});
    $('lines').replaceChildren();
    await loadShelf(); await open(made, true);
  });
};
$('re-edit').onclick = () => mayReplace() && openDesk({...track.script, title: track.title});

$('ideas').append(...IDEAS.map(text => { const b = el('button', {type: 'button', textContent: text}); b.onclick = () => { $('prompt').value = text; $('ask').requestSubmit(); }; return b; }));
(async () => {
  try {
    const s = await api('/status');
    if (!s.voices) throw new Error('Loomtone was updated but the old version is still running. In its terminal press Ctrl+C, start it again, then refresh this page.');
    $('ai-wrap').hidden = !s.arranger; $('cloud').hidden = !s.cloud;
    $('style').append(...s.styles.map(v => new Option(v))); $('key').append(...s.keys.map(v => new Option(v)));
    $('ep-ai-wrap').hidden = !s.arranger;
    $('ep-style').append(...s.styles.map(v => new Option(v)));
    const pick = (id, wanted) => {
      $(id).append(...s.voices.map(v => new Option(v.name, v.id)));
      const found = wanted.map(w => s.voices.find(v => v.name.startsWith(w))).find(Boolean);
      if (found) $(id).value = found.id;
    };
    pick('voice-a', ['Coral', 'Samantha', 'Tara']); pick('voice-b', ['Ash', 'Daniel', 'Rishi']);
    const all = await loadShelf();
    if (all.length) await open(all[0]);
  } catch (e) { say(e.message, true); }
})();
