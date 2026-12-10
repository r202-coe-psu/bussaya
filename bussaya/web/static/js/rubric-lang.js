// Rubric language switch: show rubric text in English or Thai.
// The choice is kept in localStorage and applied as <html data-rubric-lang>,
// which tailwind.input.css uses to hide the other language.
(function () {
  var KEY = 'rubricLang';
  var root = document.documentElement;

  function stored() {
    try { return localStorage.getItem(KEY); } catch (e) { return null; }
  }

  function apply(lang) {
    root.setAttribute('data-rubric-lang', lang);
    document.querySelectorAll('[data-rubric-lang-toggle] [data-lang]').forEach(function (btn) {
      var active = btn.getAttribute('data-lang') === lang;
      btn.classList.toggle('btn-primary', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
  }

  // Set early (this script loads in <head>) so the page does not flash the other language.
  var initial = stored();
  if (initial) root.setAttribute('data-rubric-lang', initial);

  document.addEventListener('DOMContentLoaded', function () {
    var toggle = document.querySelector('[data-rubric-lang-toggle]');
    var lang = stored() || (toggle && toggle.getAttribute('data-default')) || 'en';
    apply(lang);

    document.addEventListener('click', function (event) {
      var btn = event.target.closest('[data-rubric-lang-toggle] [data-lang]');
      if (!btn) return;
      var chosen = btn.getAttribute('data-lang');
      try { localStorage.setItem(KEY, chosen); } catch (e) { /* private mode */ }
      apply(chosen);
    });
  });
})();
