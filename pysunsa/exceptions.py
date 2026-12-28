

class PysunsaError(Exception):
    """Raised when Pysunsa request ends in error.
    Attributes:
        status_code - error code returned by the Sunsa API, or None if there was no
            usable response
        status - more detailed description, without the API key and the user id
    """

    def __init__(self, status_code, status):
        self.status_code = status_code
        self.status = status
