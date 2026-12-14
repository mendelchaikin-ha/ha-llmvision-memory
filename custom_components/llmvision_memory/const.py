"""Constants for LLM Vision Memory Manager."""

DOMAIN = "llmvision_memory"
LLMVISION_DOMAIN = "llmvision"

# Keys LLM Vision (v1.7.x) reads from its "Settings" config entry
CONF_MEMORY_PATHS = "memory_paths"
CONF_MEMORY_STRINGS = "memory_strings"
CONF_MEMORY_IMAGES_ENCODED = "memory_images_encoded"

MEMORY_DIR = "llmvision_memory"
STORE_KEY = "llmvision_memory.index"
STORE_VERSION = 1
SIGNAL_UPDATED = "llmvision_memory_updated"

DEFAULT_MAX_PER_PERSON = 3
ENCODE_MAX_SIDE = 512  # same size LLM Vision uses for memory images
