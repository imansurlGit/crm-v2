# Smoke-test manuel du WebSocket — à lancer à la main (`python -m
# crm.smoke_test_ws`), pas via `manage.py test` : nommé hors du motif
# `test*.py` pour ne jamais être importé par la découverte de tests Django,
# qui ne charge de toute façon pas la pile ASGI. Vérifie que
# l'authentification JWT et le refus des non-participants fonctionnent
# réellement sur le protocole WebSocket, avec le vrai routing ASGI.

import asyncio
import django
import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from channels.testing import WebsocketCommunicator  # noqa: E402
from rest_framework_simplejwt.tokens import RefreshToken  # noqa: E402

from config.asgi import application  # noqa: E402
from crm.models import Contact, ContactStatut, ContactType, Dossier, DossierCategorie, DossierStatut, User  # noqa: E402


async def main():
    commercial = autre = contact = dossier = None
    try:
        commercial = await asyncio.to_thread(
            User.objects.create_user, email="ws-test@iman.ne", password="x", role="RIS",
        )
        autre = await asyncio.to_thread(User.objects.create_user, email="ws-autre@iman.ne", password="x", role="RCB")
        contact = await asyncio.to_thread(
            Contact.objects.create, type=ContactType.PME, statut=ContactStatut.CLIENT, organisation="Acme",
            commercial_responsable=commercial,
        )
        dossier = await asyncio.to_thread(
            Dossier.objects.create, contact=contact, titre="Test WS", categorie=DossierCategorie.CLIENT,
            statut=DossierStatut.PRIS_EN_CHARGE, responsable=commercial, commercial_proprietaire=commercial,
        )

        token_ok = await asyncio.to_thread(lambda: str(RefreshToken.for_user(commercial).access_token))
        token_refuse = await asyncio.to_thread(lambda: str(RefreshToken.for_user(autre).access_token))

        comm = WebsocketCommunicator(application, f"/ws/atelier/{dossier.id}/?token={token_ok}")
        connected, _ = await comm.connect()
        print("Participant autorisé — connecté :", connected)
        await comm.disconnect()

        comm2 = WebsocketCommunicator(application, f"/ws/atelier/{dossier.id}/?token={token_refuse}")
        connected2, _ = await comm2.connect()
        print("Non-participant — connecté (doit être False) :", connected2)

        comm3 = WebsocketCommunicator(application, f"/ws/atelier/{dossier.id}/")
        connected3, _ = await comm3.connect()
        print("Sans token — connecté (doit être False) :", connected3)
    finally:
        if dossier: await asyncio.to_thread(dossier.delete)
        if contact: await asyncio.to_thread(contact.delete)
        if autre: await asyncio.to_thread(autre.delete)
        if commercial: await asyncio.to_thread(commercial.delete)


if __name__ == "__main__":
    asyncio.run(main())
