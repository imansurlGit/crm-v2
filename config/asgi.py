"""
ASGI config for config project — HTTP servi par Django, WebSocket par
Channels (authentifié par JWT, voir crm/ws_auth.py). Lancement : voir
docs/API.md.
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django_asgi_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402

from crm.routing import websocket_urlpatterns  # noqa: E402
from crm.ws_auth import JWTAuthMiddlewareStack  # noqa: E402

application = ProtocolTypeRouter({
    "http": django_asgi_app,
    "websocket": JWTAuthMiddlewareStack(URLRouter(websocket_urlpatterns)),
})
