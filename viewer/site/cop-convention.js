/* Static coordinate convention only. No telemetry reads or CoP calculation. */
(() => {
  'use strict';
  const dialog = document.getElementById('copConventionDialog');
  const closeButton = document.getElementById('copConventionClose');
  if (!dialog || !closeButton) return;
  let opener = null, restoreFocus = true;
  function open(button) {
    if (dialog.open) return;
    opener = button; restoreFocus = true;
    dialog.showModal();
    closeButton.focus();
  }
  function close(restore = true) {
    if (!dialog.open) return;
    restoreFocus = restore;
    dialog.close();
  }
  closeButton.addEventListener('click', () => close());
  dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
  dialog.addEventListener('click', event => {
    if (event.target !== dialog) return;
    const box = dialog.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) close();
  });
  dialog.addEventListener('close', () => {
    if (restoreFocus && opener?.isConnected) opener.focus();
    opener = null;
  });
  document.addEventListener('aero:signed-out', () => close(false));
  function createInfo() {
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'cop-info';
    button.setAttribute('aria-label', 'Explain CoP location and percentage convention');
    button.setAttribute('aria-haspopup', 'dialog');
    button.setAttribute('aria-controls', 'copConventionDialog');
    const dot = document.createElement('span');
    dot.textContent = 'i'; dot.setAttribute('aria-hidden', 'true');
    button.append(dot);
    button.addEventListener('click', () => open(button));
    return button;
  }
  globalThis.AeroCoP = Object.freeze({createInfo, isOpen:() => dialog.open, close:() => close(false)});
})();
