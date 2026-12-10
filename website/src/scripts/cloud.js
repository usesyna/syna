// Sends the waitlist form as JSON and shows the result inline.
const form = document.querySelector('form[data-waitlist]');
if (form) {
  const status = form.querySelector('.wl-status');
  const button = form.querySelector('button[type=submit]');
  const label = button.querySelector('span');
  const idle = label.textContent;
  const errors = JSON.parse(form.dataset.errors || '{}');
  const show = (text, kind) => {
    status.textContent = text;
    status.dataset.kind = kind;
  };
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const email = String(data.get('email') || '').trim();
    const field = form.querySelector('#wl-email');
    field.removeAttribute('aria-invalid');
    if (!field.checkValidity() || !email) {
      field.setAttribute('aria-invalid', 'true');
      field.focus();
      return show(errors.invalid_email, 'error');
    }
    if (!data.get('consent')) {
      form.querySelector('input[name=consent]').focus();
      return show(errors.consent_required, 'error');
    }
    button.disabled = true;
    label.textContent = form.dataset.sending;
    show('', '');
    try {
      const res = await fetch(form.action, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({
          email,
          name: data.get('name') || '',
          team_size: data.get('team_size') || '',
          locale: data.get('locale'),
          consent: true,
          website: data.get('website') || '',
        }),
      });
      const body = await res.json().catch(() => ({}));
      if (res.ok && body.ok) {
        form.classList.add('is-done');
        show(form.dataset.success, 'ok');
        return;
      }
      show(errors[body.error] || errors.generic, 'error');
    } catch {
      show(errors.generic, 'error');
    } finally {
      button.disabled = false;
      label.textContent = idle;
    }
  });
}
