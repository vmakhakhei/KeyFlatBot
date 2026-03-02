"""Tests for seotools module."""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

import pytest
from kufar.seotools import SeoTools, get_location_name, title_case_ru


def test_title_case_ru():
    """Test Russian title case formatting."""
    # Basic cases
    assert title_case_ru("минск") == "Минск"
    assert title_case_ru("город минск") == "Город Минск"
    assert title_case_ru("брестская область") == "Брестская Область"
    assert title_case_ru("солигорск район") == "Солигорск Район"
    
    # Edge cases
    assert title_case_ru("") == ""
    assert title_case_ru("   ") == ""
    assert title_case_ru("м") == "М"
    assert title_case_ru("м и н с к") == "М И Н С К"
    
    # Preserve existing capitalization
    assert title_case_ru("Минск") == "Минск"
    assert title_case_ru("Город Минск") == "Город Минск"


def test_seotools_resolve_id_and_name():
    """Test SeoTools ID resolution and reverse lookup."""
    seo = SeoTools()
    
    # Test resolve_id - should find existing cities (using real IDs from locations.json)
    assert seo.resolve_id("минск") == "240"
    assert seo.resolve_id("брест") == "332"
    assert seo.resolve_id("гомель") == "533"
    
    # Test resolve_name - should find names by ID
    assert seo.resolve_name("240") == "минск"
    assert seo.resolve_name("332") == "брест"
    assert seo.resolve_name("533") == "гомель"
    
    # Test case-insensitive search
    assert seo.resolve_id("Минск") == "240"
    assert seo.resolve_id("МИНСК") == "240"
    
    # Test non-existent cities
    assert seo.resolve_id("несуществующийгород") is None
    assert seo.resolve_name("99999") is None


def test_get_location_name():
    """Test get_location_name function with fallback."""
    # Existing cities (using real IDs)
    assert get_location_name("240") == "Минск"
    assert get_location_name("332") == "Брест"
    assert get_location_name("533") == "Гомель"
    
    # Non-existent ID - should return ID as string
    assert get_location_name("99999") == "99999"
    assert get_location_name("") == ""
    assert get_location_name(None) == "None"
    
    # Test with Title Case
    assert get_location_name("240") == "Минск"  # Should be title case


def test_popular_cities_integration():
    """Test that popular cities configuration works with location resolution."""
    from kufar.seotools import SeoTools
    
    seo = SeoTools()
    
    # Check that all popular cities exist in locations (using real IDs)
    popular_cities = {
        "240": "Минск",
        "332": "Брест",
        "533": "Гомель",
        "433": "Витебск",
        "633": "Гродно",
        "743": "Могилёв",
        "330": "Барановичи",
        "231": "Борисов",
        "343": "Пинск",
        "441": "Орша",
        "542": "Мозырь",
        "247": "Солигорск"
    }
    
    for city_id, expected_name in popular_cities.items():
        # Verify ID exists
        assert seo.resolve_name(city_id) is not None
        # Verify get_location_name returns correct title case
        assert get_location_name(city_id) == expected_name


def test_fuzzy_search_simulation():
    """Simulate fuzzy search functionality used in handle_text_input."""
    seo = SeoTools()
    
    # Test search by substring - access locations attribute
    assert hasattr(seo, 'locations')
    
    # Get the locations dictionary
    locations = seo.locations
    
    # Test search by substring
    query = "мин"
    matches = []
    for city_name, city_id in locations.items():
        if query.lower() in city_name.lower():
            matches.append((city_name, city_id))
    
    # Should find at least "минск"
    assert len(matches) >= 1
    assert any("минск" in name for name, _ in matches)
    
    # Test search with different case
    query = "Мин"
    matches = []
    for city_name, city_id in locations.items():
        if query.lower() in city_name.lower():
            matches.append((city_name, city_id))
    
    assert len(matches) >= 1
    
    # Test no matches
    query = "xyz123nonexistent"
    matches = []
    for city_name, city_id in locations.items():
        if query.lower() in city_name.lower():
            matches.append((city_name, city_id))
    
    assert len(matches) == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])