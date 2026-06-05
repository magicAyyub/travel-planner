from typing import List, Dict, Any, Optional
from openai import AsyncOpenAI
from app.core.config import settings

class ExplanationService:
    def __init__(self):
        # Configure client for Groq API
        self.is_mock = (
            not settings.GROQ_KEY or 
            settings.GROQ_KEY == "YOUR_GROQ_KEY"
        )
        if not self.is_mock:
            self.client = AsyncOpenAI(
                base_url="https://api.groq.com/openai/v1",
                api_key=settings.GROQ_KEY
            )

    async def generate_explanation(
        self, 
        activity_name: str, 
        description: str, 
        category: str,
        user_interests: Optional[List[str]] = None
    ) -> str:
        # Generate a personalized explanation for why this activity is recommended
        if self.is_mock:
            return self._get_rule_based_explanation(activity_name, category, user_interests)
            
        interests_str = ", ".join(user_interests) if user_interests else "your general preferences"
        system_prompt = (
            "You are a travel assistant. Write a short, single-sentence explanation (in French) "
            "explaining why the user should visit this activity based on their interests.\n"
            "Format: Start directly with the reason. Keep it natural, under 25 words."
        )
        user_prompt = (
            f"Activity: {activity_name}\n"
            f"Category: {category}\n"
            f"Description: {description}\n"
            f"User Interests: {interests_str}\n"
        )
        
        try:
            response = await self.client.chat.completions.create(
                model=settings.GROQ_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.5,
                max_tokens=80
            )
            explanation = response.choices[0].message.content
            return explanation.strip() if explanation else self._get_rule_based_explanation(activity_name, category, user_interests)
        except Exception:
            return self._get_rule_based_explanation(activity_name, category, user_interests)

    def _get_rule_based_explanation(
        self, 
        activity_name: str, 
        category: str, 
        user_interests: Optional[List[str]] = None
    ) -> str:
        # Fallback explanation matching user interests or category
        if user_interests and any(interest.lower() in category.lower() for interest in user_interests):
            return f"Recommandé car cette activité correspond directement à votre intérêt pour le/la {category}."
        return f"Cette activité incontournable de type {category} est sélectionnée pour enrichir votre séjour."

explanation_service = ExplanationService()
