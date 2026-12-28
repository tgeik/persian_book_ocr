import os
from google import genai

def get_client(api_key: str = None, env_var: str = "GEMINI_API_KEY") -> genai.Client:
    """
    Initializes and returns a Google GenAI Client safely.
    
    This function checks for the API key in the following order:
    1. The explicit `api_key` argument passed directly.
    2. The environment variable specified by `env_var` (defaults to GEMINI_API_KEY).
    
    Args:
        api_key (str, optional): The actual API key string. Overrides the environment variable if provided.
        env_var (str, optional): The name of the environment variable containing the API key.
        
    Returns:
        genai.Client: An initialized Google GenAI client ready to make requests.
        
    Raises:
        ValueError: If no API key could be found either explicitly or in the environment.
    """
    final_key = api_key
    
    if not final_key and env_var:
        final_key = os.environ.get(env_var)

    if not final_key:
        err_msg = "API Key not found. "
        if env_var:
            err_msg += f"Please pass 'api_key' directly, or set the '{env_var}' environment variable."
        else:
            err_msg += "Please pass 'api_key' directly."
        raise ValueError(err_msg)

    return genai.Client(api_key=final_key)
