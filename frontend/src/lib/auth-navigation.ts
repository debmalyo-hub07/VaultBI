// Use a full document load to discard cached state across portal changes.
export function replacePortal(path: "/admin" | "/workspace" | "/admin/login" | "/admin/invitations") {
  window.location.replace(path);
}

export function openConsent(url: URL) {
  window.location.assign(url.href);
}

export function reloadSession() {
  window.location.reload();
}
