"""Does a saved tool do what a new request asks for? One line per rule or mistake it prevents."""

import json

import pytest

from benchmarks.dry_run_architect import DryRunArchitect, load_tasks
from skill_registry.intent import mismatch

TOOLS = {
    "celsius_to_fahrenheit": "Converts a temperature from Celsius to Fahrenheit.",
    "binary_to_decimal": "Converts a binary string to a decimal integer.",
    "decode_url": "Decodes a percent-encoded URL string.",
    "encode_base64": "Encodes a string to Base64.",
    "parse_csv": "Parses CSV text and returns a list of JSON objects.",
    "compound_interest": "Calculates the compound interest from principal, annual rate and time in years.",
    "sort_dictionary_by_value": "Sorts a dictionary by its values.",
    "count_vowels": "Counts the vowels in a given string.",
    "count_unique_words": "Counts the number of unique words in a text.",
    "weighted_average": "Calculates the weighted average of a list of values with weights.",
    "second_largest": "Finds the second largest number in a list.",
    "gcd": "Computes the greatest common divisor of two integers.",
    "validate_ipv4": "Checks whether a string is a valid IPv4 address.",
    "validate_email_address": "Checks whether a given string is a valid email address.",
    "factorial": "Calculates the factorial of a non-negative integer.",
    "sort_numbers": "Sorts a list of numbers in ascending or descending order.",
    "reverse_string": "Reverses a string.",
}


@pytest.mark.parametrize("request_text, tool", [
    ("convert celsius to fahrenheit", "celsius_to_fahrenheit"),
    ("I need a tool that turns a Celsius temperature into Fahrenheit, please", "celsius_to_fahrenheit"),
    ("Fahrenheit from Celsius", "celsius_to_fahrenheit"),
    ("Given a temperature in Celsius, calculate it in Fahrenheit", "celsius_to_fahrenheit"),
    ("convert 30 degrees celsius to fahrenheit", "celsius_to_fahrenheit"),  # 30 is an input
    ("change a binary number into a decimal number", "binary_to_decimal"),
    ("decode a percent-encoded url", "decode_url"),
    ("base64 encode a string", "encode_base64"),
    ("turn csv into json", "parse_csv"),
    ("How many vowels are in a word?", "count_vowels"),
    ("greatest common divisor of 12 and 18", "gcd"),  # the initials explain the name
    ("is this a valid IPv4 address?", "validate_ipv4"),
    ("email address validation", "validate_email_address"),
    ("What is the factorial of 7?", "factorial"),
    ("sort numbers in descending order", "sort_numbers"),
    ("reverse a sentence", "reverse_string"),
])
def test_other_words_for_the_same_job_fit(request_text, tool):
    assert mismatch(request_text, tool, TOOLS[tool]) is None


@pytest.mark.parametrize("request_text, tool, reason", [
    # The tool does not know an important word.
    ("calculate simple interest", "compound_interest", "does not know 'simple'"),
    ("count the consonants in a string", "count_vowels", "does not know 'consonants'"),
    ("sort a dictionary by its keys", "sort_dictionary_by_value", "does not know 'keys'"),
    ("convert kelvin to fahrenheit", "celsius_to_fahrenheit", "does not know 'kelvin'"),
    ("check an IPv6 address", "validate_ipv4", "does not know '6'"),
    ("convert text to base32", "encode_base64", "does not know '32'"),
    ("convert a csv file to xml", "parse_csv", "does not know"),
    # The request does not ask for what the tool's name says.
    ("encode text for a url", "decode_url", "does not mention 'decode'"),
    ("count the words in a text", "count_unique_words", "does not mention 'unique'"),
    ("average of a list of values", "weighted_average", "does not mention 'weighted'"),
    ("find the largest number in a list", "second_largest", "does not mention 'second'"),
    # The other way round.
    ("convert fahrenheit to celsius", "celsius_to_fahrenheit", "other direction"),
    ("celsius from fahrenheit", "celsius_to_fahrenheit", "other direction"),
    ("to celsius from fahrenheit", "celsius_to_fahrenheit", "other direction"),
    ("Given a temperature in Fahrenheit, calculate it in Celsius", "celsius_to_fahrenheit", "other direction"),
    ("a decimal integer as a binary string", "binary_to_decimal", "other direction"),
    ("turn json into csv", "parse_csv", "other direction"),
    # Which way round? Better a new tool than the wrong one.
    ("celsius fahrenheit converter", "celsius_to_fahrenheit", "other direction"),
])
def test_a_different_job_does_not_fit(request_text, tool, reason):
    assert reason in (mismatch(request_text, tool, TOOLS[tool]) or "it fits")


def test_the_words_of_the_original_request_count_too():
    description = "Calculates the Equated Monthly Installment for principal, rate and months."
    assert mismatch("emi for a car loan", "calculate_emi", description) is not None
    assert mismatch("emi for a car loan", "calculate_emi", description, "I need the emi for my car loan") is None


def test_none_of_the_benchmark_tools_fits_the_task_of_another():
    tasks = [task for task in load_tasks() if task["category"] == "cold_start"]
    tools = [(task, DryRunArchitect().synthesize(task["description"], attempt=2)) for task in tasks]
    fitting = [
        (task["task_id"], built_for["task_id"])
        for task in tasks for built_for, tool in tools
        if mismatch(task["description"], tool.tool_name, tool.description, built_for["description"]) is None
    ]
    assert fitting == [(task["task_id"], task["task_id"]) for task in tasks]


@pytest.mark.parametrize("text", ["", "   ", "???", "12 34", "எண்ணை மாற்று", "to", "from to from to", "given , ", "a" * 5000, "to " * 2000])
def test_unusual_requests_are_no_problem(text):
    for tool, description in TOOLS.items():
        assert mismatch(text, tool, description) is None or json.dumps(mismatch(text, tool, description))
    mismatch("convert celsius to fahrenheit", "x", text)


# --- Found by an independent review: (tool, description, built for, request) -----------

LARGEST = ("find_max", "Finds the largest number in a list of numbers.", "largest number in a list")
SPEED = ("kmh_to_ms", "Converts a speed from kilometers per hour to meters per second.", "km/h to m/s")
DATES = ("convert_date_format", "Converts a date string from DD/MM/YYYY format to YYYY-MM-DD format.",
         "convert a date from dd/mm/yyyy to yyyy-mm-dd")
FACTORS = ("prime_factors", "Computes the prime factors of a given integer.", "prime factors of a number")
DAYS = ("days_between_dates", "Calculates the number of days between two dates.", "days between two dates")
PRIME = ("is_prime", "Checks whether a given integer is a prime number.", "check if a number is prime")
CHUNKS = ("chunk_list", "Splits a list into chunks of a given size.", "split a list into chunks")
GCD = ("gcd", "Computes the greatest common divisor of two integers.", "greatest common divisor of two numbers")
REVERSE = ("reverse_words", "Reverses the order of the words in a sentence.", "reverse the words in a sentence")
AVERAGE_SPEED = ("calculate_speed", "Calculates the average speed from distance and time.",
                 "calculate speed from distance and time")


@pytest.mark.parametrize("tool, request_text", [
    (LARGEST, "2nd largest number in a list"),
    (LARGEST, "find the 3 largest numbers in a list"),
    (SPEED, "m/s to km/h"),
    (DATES, "convert a date from yyyy-mm-dd to dd/mm/yyyy"),
    (AVERAGE_SPEED, "calculate the distance with speed and time"),
    (FACTORS, "how many prime factors does a number have"),
    (DAYS, "list all days between two dates"),
    (PRIME, "find prime numbers"),
    (CHUNKS, "split a string into chunks"),
    (GCD, "greatest common divisor of a list of numbers"),
    (REVERSE, "reverse each word in a sentence"),
])
def test_another_kind_of_job_is_refused(tool, request_text):
    assert mismatch(request_text, *tool) is not None


@pytest.mark.parametrize("tool, request_text", [
    (LARGEST, "largest of 5 numbers"),
    (SPEED, "100 km/h in m/s"),
    (DATES, "change a date from dd/mm/yyyy to yyyy-mm-dd"),
    (AVERAGE_SPEED, "calculate the speed with distance and time"),
    (DAYS, "how many days are between two dates"),
    (PRIME, "find out if a number is prime"),
    (GCD, "gcd of 12 and 18"),
    (("degrees_to_radians", "Converts an angle from degrees to radians.", ""), "180 degrees in radians"),
    (("km_to_miles", "Converts a distance from kilometers to miles.", ""), "convert kilometres to miles"),
    (("count_sentences", "Counts the number of sentences in a text.", ""), "how many sentences are in a text"),
    (("generate_uuid", "Generates a random UUID.", ""), "uuid generator"),
    (("check_password_strength", "Rates the strength of a password from 0 to 4.", ""), "calculate the strength of a password"),
    (("text_similarity", "Calculates how similar two texts are.", ""), "similarity of two texts"),
])
def test_the_same_job_in_other_words_still_fits(tool, request_text):
    assert mismatch(request_text, *tool) is None
