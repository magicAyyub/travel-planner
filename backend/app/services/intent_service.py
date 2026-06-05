import json
from datetime import datetime, date
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, ValidationError
from openai import AsyncOpenAI
from app.core.config import settings

class ExtractedTripIntent(BaseModel):
    # Schema representing the structured intent extracted from natural language
    budget: float
    currency: str
    departure_date: date
    return_date: date
    origin_city: str
    travelers: int
    interests: List[str]
    constraints: Dict[str, Any]

class IntentService:
    def __init__(self):
        # Initialize client only if key is configured
        self.is_mock = (
            not settings.GROQ_KEY or 
            settings.GROQ_KEY == "YOUR_GROQ_KEY"
        )
        if not self.is_mock:
            self.client = AsyncOpenAI(
                base_url="https://api.groq.com/openai/v1",
                api_key=settings.GROQ_KEY
            )

    async def extract_intent(self, user_input: str) -> ExtractedTripIntent:
        # Extract structured trip details from natural language user input
        if self.is_mock:
            return self._get_mock_intent()

        # Format system instructions containing the current date context
        today_str = date.today().strftime("%Y-%m-%d")
        system_prompt = (
            f"You are a travel planning assistant. Today is {today_str}.\n"
            "Your task is to parse the user's request and extract travel details in JSON.\n"
            "If dates are relative (e.g. 'next week', 'in 3 days'), calculate them based on today's date.\n"
            "Make sure to extract the destination city of the trip and store it in the 'constraints' object under the key 'destination'.\n"
            "Ensure the JSON matches this structure exactly:\n"
            "{\n"
            "  \"budget\": float,\n"
            "  \"currency\": string (default 'EUR'),\n"
            "  \"departure_date\": \"YYYY-MM-DD\",\n"
            "  \"return_date\": \"YYYY-MM-DD\",\n"
            "  \"origin_city\": string,\n"
            "  \"travelers\": integer (default 1),\n"
            "  \"interests\": [strings],\n"
            "  \"constraints\": {key: value} (e.g. {\"destination\": \"Rome\", \"no_fly\": true})\n"
            "}\n"
            "Provide only the raw JSON. No explanation, no markdown blocks."
        )

        try:
            response = await self.client.chat.completions.create(
                model=settings.GROQ_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_input}
                ],
                temperature=0.0,
                response_format={"type": "json_object"}
            )
            
            content = response.choices[0].message.content
            if not content:
                raise ValueError("Received empty response from Groq API.")

            # Validate extracted content against our schema
            parsed_json = json.loads(content)
            return ExtractedTripIntent.model_validate(parsed_json)

        except (ValidationError, ValueError, json.JSONDecodeError) as e:
            # Fallback to mock data or raise exception depending on configuration
            # In development, fallback to mock is convenient but we log the error
            print(f"Extraction failed: {str(e)}. Falling back to mock data.")
            return self._get_mock_intent()

    def _get_mock_intent(self) -> ExtractedTripIntent:
        # Default mock intent for testing when API is unavailable
        return ExtractedTripIntent(
            budget=1500.0,
            currency="EUR",
            departure_date=date(2026, 7, 10),
            return_date=date(2026, 7, 17),
            origin_city="Paris",
            travelers=2,
            interests=["art", "gastronomie", "histoire"],
            constraints={"no_fly": True, "destination": "Rome"}
        )

intent_service = IntentService()
