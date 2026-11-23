'use strict';

function createAlarmDialog(dialog, button, errorText, acknowledge) {
  let generation = 0;
  dialog.oncancel = event => event.preventDefault();
  button.onclick = async () => {
    if (!dialog.open || button.disabled) return;
    const request = generation;
    button.disabled = true;
    errorText.textContent = '';
    try {
      await acknowledge();
    } catch (error) {
      if (request === generation && dialog.open) {
        errorText.textContent = error.message;
        button.disabled = false;
        button.focus();
      }
    }
  };
  return state => {
    const show = state === 'ALARM';
    if (show === dialog.open) return;
    ++generation;
    if (show) {
      button.disabled = false;
      errorText.textContent = '';
      dialog.showModal();
      button.focus();
    } else {
      dialog.close();
    }
  };
}
