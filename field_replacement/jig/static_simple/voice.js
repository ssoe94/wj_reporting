'use strict';

function voiceTransition(previous, current) {
  const changed = previous?.state !== current.state;
  if (current.state === 'WAIT_WORK' && current.needs_reopen && (changed || !previous?.needs_reopen)) {
    return ['ready_tone', 'reopen_zh'];
  }
  if (!changed) return null;
  switch (current.state) {
    case 'WAIT_WORK': return ['ready_tone', 'ready_zh'];
    case 'OK': return ['ok_tone', 'ok_zh'];
    case 'ALARM': return ['warning_tone', 'ng_zh'];
    case 'CAMERA_LOST': return ['warning_tone', 'warning_tone'];
    case 'EMPTY': return previous?.state === 'ALARM' ? ['product_tone', 'product_zh'] : null;
    default: return null;
  }
}

function createVoicePlayer(onError) {
  const audio = new Audio();
  let enabled = false, playing = false, pending = [], generation = 0;

  function stop() {
    ++generation;
    pending = [];
    playing = false;
    audio.pause();
    audio.onended = audio.onerror = null;
  }

  function next() {
    if (!enabled || playing || !pending.length) return;
    playing = true;
    const id = ++generation;
    const fail = () => {
      if (id !== generation) return;
      stop();
      onError('PC 소리를 재생하지 못했습니다. / 无法播放电脑提示音。');
    };
    audio.onended = () => {
      if (id !== generation) return;
      playing = false;
      next();
    };
    audio.onerror = fail;
    audio.src = '/ui/audio/notify_' + pending.shift() + '.wav';
    audio.play().then(() => {
      if (id === generation) onError('');
    }).catch(fail);
  }

  return {
    configure(active, volume) {
      enabled = active && volume > 0;
      audio.volume = volume / 100;
      if (!enabled && playing) stop();
    },
    play(clips, urgent = false) {
      if (!enabled || !clips) return;
      if (urgent) stop();
      pending.push(...clips);
      next();
    },
  };
}
