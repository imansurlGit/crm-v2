"""Authentification JWT par paramètre d'URL (?token=...) — uniquement pour
les routes de téléchargement de fichiers. L'application mobile ouvre une
photo ou un PDF directement dans le visualiseur du téléphone (ou dans un
composant Image), qui ne peut pas poser d'en-tête Authorization. Même
principe que le WebSocket (voir crm/ws_auth.py)."""

from rest_framework_simplejwt.authentication import JWTAuthentication


class JWTQueryParamAuthentication(JWTAuthentication):
    def authenticate(self, request):
        token = request.query_params.get("token")
        if not token:
            return None
        validated = self.get_validated_token(token)
        return self.get_user(validated), validated


TELECHARGEMENT_AUTH = [JWTAuthentication, JWTQueryParamAuthentication]
