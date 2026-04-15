CORE_BASE_URL_TEMPLATE = (
    "https://raw.githubusercontent.com/home-assistant/core/{version}"
)
REQUIREMENT_FILES = [
    "requirements_all.txt",
    "requirements.txt",
    "homeassistant/package_constraints.txt",
]
REQUIREMENTS_FILE_MAIN = "requirements_all.txt"
IGNORED_PACKAGES = [
    "uv"  # handled in Dockerfile
]
