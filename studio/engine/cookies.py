"""Choix du ou des cookies Codawar à utiliser pour une requête."""


class CookieResolver:
    def __init__(self, store):
        self.store = store

    def any(self):
        """Premier cookie de compte configuré, sinon celui des réglages globaux."""
        for u in self.store.users_with_cookie():
            return u["cookie"]
        return self.store.settings.get("cookie", "")

    def for_owner(self, uid):
        """Cookie du propriétaire d'un calque ; "" s'il n'en a pas.

        Jamais de repli sur le cookie d'un autre compte : ses crédits et sa cadence
        seraient consommés à son insu.
        """
        u = self.store.users.get(uid) if uid else None
        return (u.get("cookie") if u else "") or ""

    def for_layer(self, layer):
        """Cookies utilisables pour lire le canvas d'un calque : celui de son auteur."""
        owner = self.for_owner((layer or {}).get("owner"))
        return [owner] if owner else []
