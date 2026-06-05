import json
import logging
from typing import Optional
from pydantic import BaseModel
from openai import AsyncOpenAI
from app.core.config import settings

logger = logging.getLogger("app.services.input_validator")


class ValidationResult(BaseModel):
    valid: bool
    message: Optional[str] = None   # Message à afficher à l'utilisateur si invalide


class InputValidatorService:
    """
    Valide qu'un input en langage naturel contient les informations
    minimales pour lancer le pipeline de planification.
    Informations requises : destination, dates de départ et retour, budget.
    """

    REQUIRED_FIELDS = {
        "destination": "la ville ou le pays de destination",
        "departure_date": "la date de départ",
        "return_date": "la date de retour",
        "budget": "le budget approximatif",
    }

    def __init__(self):
        self.is_mock = (
            not settings.GROQ_KEY
            or settings.GROQ_KEY == "YOUR_GROQ_KEY"
        )
        if not self.is_mock:
            self.client = AsyncOpenAI(
                base_url="https://api.groq.com/openai/v1",
                api_key=settings.GROQ_KEY,
            )

    async def validate(self, user_input: str) -> ValidationResult:
        if self.is_mock:
            return ValidationResult(valid=True)

        system_prompt = (
            "Tu es un assistant qui vérifie si une demande de voyage contient "
            "toutes les informations nécessaires.\n\n"
            "Informations OBLIGATOIRES :\n"
            "- destination (ville ou pays)\n"
            "- date de départ\n"
            "- date de retour\n"
            "- budget\n\n"
            "Réponds UNIQUEMENT avec un objet JSON brut, sans backticks :\n"
            "{\n"
            '  "valid": true/false,\n'
            '  "missing": ["liste des infos manquantes en français"],\n'
            '  "message": "message friendly à afficher à l\'utilisateur si invalide, null si valid"\n'
            "}\n\n"
            "Si toutes les infos sont présentes → valid: true, message: null.\n"
            "Si des infos manquent → valid: false, message: phrase naturelle et bienveillante "
            "qui liste ce qui manque et invite l'utilisateur à compléter.\n"
            "Le message doit être court, direct, en français, sans bullet points."
        )

        try:
            response = await self.client.chat.completions.create(
                model=settings.GROQ_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_input},
                ],
                temperature=0.0,
                max_tokens=200,
            )

            raw = response.choices[0].message.content.strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
                raw = raw.strip()

            data = json.loads(raw)
            return ValidationResult(
                valid=bool(data.get("valid", False)),
                message=data.get("message"),
            )

        except Exception as e:
            logger.error(f"InputValidator error: {e}")
            # En cas d'erreur du validateur, on laisse passer
            # pour ne pas bloquer l'utilisateur inutilement
            return ValidationResult(valid=True)


input_validator = InputValidatorService()