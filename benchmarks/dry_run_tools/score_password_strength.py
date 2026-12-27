def score_password_strength(password: str) -> int:
    """Score a password from 0 (empty) to 100.

    Length gives up to 40 points (4 per character). Lowercase letters, uppercase
    letters, digits and symbols give 15 points each.
    """
    kinds = [
        any(char.islower() for char in password),
        any(char.isupper() for char in password),
        any(char.isdigit() for char in password),
        any(not char.isalnum() for char in password),
    ]
    return min(len(password) * 4, 40) + 15 * sum(kinds)
