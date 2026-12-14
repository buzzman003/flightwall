'use strict';

// Only an invitation. Never read private topics or change consent from Companion.
(() => {
  const key = 'flightwall.companion.design-tip.v1';
  let dismissed = false;
  let card;

  function remove() {
    card?.remove();
    card = null;
  }

  window.showInspirationNudge = (person, offer) => {
    if (person !== 'lisa' || offer !== true || dismissed) return remove();
    try {
      if (window.localStorage.getItem(key) === 'hidden') return remove();
    } catch { /* The browser may block local storage. */ }
    if (card) return; // Keep the disclosure open across automatic refreshes.

    const make = (tag, text, className = '') => {
      const el = document.createElement(tag);
      el.textContent = text;
      el.className = className;
      return el;
    };
    card = make('section', '');
    const row = make('div', '', 'row');
    const dismiss = make('button', 'Dismiss', 'link');
    dismiss.type = 'button';
    dismiss.onclick = () => {
      dismissed = true;
      try { window.localStorage.setItem(key, 'hidden'); } catch { /* This page only. */ }
      remove();
    };
    row.append(make('p', 'For Lisa', 'tag'), dismiss);
    const more = make('details', '');
    more.append(
      make('summary', 'How to choose your topics'),
      make('p', 'On the computer, open Flight Wall Setup → Lisa’s private space. Choose private cards and inspiration, add topics you like, then review and save your choices.'),
      make('p', 'For AI ideas, separately approve OpenAI in Helpful connections. Flight Wall sends only your chosen topics for this feature. It can generate ideas automatically every six hours and may use API credits.'),
      make('p', 'Private cards appear on TV only when you’re home, Chris and the kids are away, and Guest mode is off.', 'hint')
    );
    card.append(row, make('h2', 'A creative break?'),
      make('p', 'Try a short art or decorating idea on your TV, like building a color palette from a favorite photo.'), more);
    document.getElementById('home').prepend(card);
  };
})();
