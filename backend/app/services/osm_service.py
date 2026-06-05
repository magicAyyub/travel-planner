# app/services/osm_service.py
import logging
import requests
from typing import List, Dict, Any, Tuple

logger = logging.getLogger("app.services.osm_service")

# Mapping tes interests LangGraph → tags OSM
INTEREST_TO_OSM = {
    "culture":      '[~"tourism"~"museum|gallery|artwork|heritage"]',
    "nature":       '[~"leisure"~"park|nature_reserve|garden"]',
    "gastronomie":  '[~"amenity"~"restaurant|cafe|bar|food_court"]',
    "sport":        '[~"leisure"~"sports_centre|stadium|fitness"]',
    "shopping":     '[~"shop"~"mall|market|department_store"]',
    "religion":     '[~"amenity"~"place_of_worship"]',
    "histoire":     '["historic"]',
}

DEFAULT_TAGS = '[~"tourism"~"attraction|museum|viewpoint|artwork"]'


class OSMService:

    def _build_overpass_query(self, city: str, tags: str, limit: int = 30) -> str:
        return f"""
        [out:json][timeout:30];
        area[name="{city}"]->.searchArea;
        (
          node{tags}(area.searchArea);
          way{tags}(area.searchArea);
        );
        out center {limit};
        """

    def _parse_elements(self, elements: List[Dict]) -> List[Dict[str, Any]]:
        results = []
        for el in elements:
            tags = el.get("tags", {})
            name = tags.get("name") or tags.get("name:fr") or tags.get("name:en")
            if not name:
                continue

            lat = el.get("lat") or el.get("center", {}).get("lat")
            lon = el.get("lon") or el.get("center", {}).get("lon")

            results.append({
                "name": name,
                "category": self._guess_category(tags),
                "description": tags.get("description") or tags.get("wikipedia", ""),
                "price": 0.0,  # OSM ne donne pas de prix
                "rating": 4.0, # Valeur neutre par défaut
                "score": None,
                "extra_metadata": {
                    "lat": lat,
                    "lon": lon,
                    "website": tags.get("website", ""),
                    "opening_hours": tags.get("opening_hours", ""),
                    "source": "openstreetmap"
                }
            })
        return results

    def _guess_category(self, tags: Dict) -> str:
        if tags.get("tourism"):     return tags["tourism"]
        if tags.get("amenity"):     return tags["amenity"]
        if tags.get("leisure"):     return tags["leisure"]
        if tags.get("historic"):    return "historic"
        if tags.get("shop"):        return "shopping"
        return "attraction"

    async def get_hidden_gems(
        self, 
        city: str, 
        interests: List[str] = None
    ) -> Tuple[List[Dict[str, Any]], bool]:
        """
        Remplace web_search_service.get_hidden_gems()
        Retourne (candidates, fallback_used)
        """
        # Choix des tags selon les intérêts
        if interests:
            tags = next(
                (INTEREST_TO_OSM[i] for i in interests if i.lower() in INTEREST_TO_OSM),
                DEFAULT_TAGS
            )
        else:
            tags = DEFAULT_TAGS

        query = self._build_overpass_query(city, tags)

        try:
            response = requests.post(
                "https://overpass-api.de/api/interpreter",
                data={"data": query},
                timeout=35
            )
            response.raise_for_status()
            elements = response.json().get("elements", [])
            candidates = self._parse_elements(elements)

            if candidates:
                logger.info(f"OSM: {len(candidates)} lieux trouvés pour {city}")
                return candidates, False  # fallback_used = False ✅

        except Exception as e:
            logger.error(f"Overpass API error: {e}")

        # Fallback Wikivoyage si OSM échoue
        return await self._wikivoyage_fallback(city)

    async def _wikivoyage_fallback(
        self, city: str
    ) -> Tuple[List[Dict[str, Any]], bool]:
        try:
            resp = requests.get(
                f"https://fr.wikivoyage.org/api/rest_v1/page/summary/{city}",
                timeout=10
            ).json()
            description = resp.get("extract", "")
            if description:
                return [{
                    "name": city,
                    "category": "destination",
                    "description": description,
                    "price": 0.0,
                    "rating": 4.0,
                    "score": None,
                    "extra_metadata": {"source": "wikivoyage"}
                }], True  # fallback_used = True
        except Exception as e:
            logger.error(f"Wikivoyage fallback error: {e}")

        return [], True


osm_service = OSMService()