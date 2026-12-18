"""Exceptions métier et gestionnaires HTTP centralisés."""

from typing import Any
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class SitadelAppError(Exception):
    """Exception de base pour l'API Sitadel Explorer."""

    def __init__(
        self,
        message: str,
        status_code: int = 500,
        error_code: str = "internal_error",
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.detail = detail


class SDESValidationError(SitadelAppError):
    """Paramètre ou filtre invalide rejeté avant ou par l'API SDES DiDo."""

    def __init__(self, message: str, detail: Any = None) -> None:
        super().__init__(message=message, status_code=400, error_code="validation_error", detail=detail)


class ProjectNotFoundError(SitadelAppError):
    """Projet introuvable dans le jeu Sitadel spécifié."""

    def __init__(self, dataset: str, permit_id: str) -> None:
        super().__init__(
            message=f"Autorisation '{permit_id}' introuvable dans le fichier '{dataset}'.",
            status_code=404,
            error_code="project_not_found",
            detail={"dataset": dataset, "permit_id": permit_id},
        )


class SDESTimeoutError(SitadelAppError):
    """Dépassement du délai d'attente lors de l'appel à l'API SDES."""

    def __init__(self, message: str = "L'API officielle SDES met trop de temps à répondre.") -> None:
        super().__init__(message=message, status_code=504, error_code="sdes_timeout")


class SDESRateLimitError(SitadelAppError):
    """Limitation de débit renvoyée par l'API SDES."""

    def __init__(self, message: str = "Limite de requêtes atteinte sur l'API SDES, réessayez dans quelques instants.") -> None:
        super().__init__(message=message, status_code=429, error_code="sdes_rate_limited")


class SDESUpstreamError(SitadelAppError):
    """Erreur réseau ou erreur serveur 5xx provenant de l'API SDES."""

    def __init__(self, message: str, detail: Any = None) -> None:
        super().__init__(message=message, status_code=502, error_code="sdes_upstream_error", detail=detail)


def register_exception_handlers(app: FastAPI) -> None:
    """Enregistre les handlers JSON homogènes sur l'application FastAPI."""

    @app.exception_handler(SitadelAppError)
    async def sitadel_error_handler(_request: Request, exc: SitadelAppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": exc.error_code,
                "message": exc.message,
                "detail": exc.detail,
            },
        )
