document.addEventListener("DOMContentLoaded", () => {
  const autofocus = document.querySelector("[data-autofocus]");
  if (autofocus instanceof HTMLElement) {
    autofocus.focus({ preventScroll: true });
  }

  document.querySelectorAll("form").forEach((form) => {
    form.addEventListener("submit", () => {
      const button = form.querySelector("button[type='submit']");
      if (button instanceof HTMLButtonElement) {
        button.disabled = true;
        button.setAttribute("aria-busy", "true");
        button.dataset.originalLabel = button.textContent || "";
        button.textContent = "Working…";
      }
    });
  });
});
