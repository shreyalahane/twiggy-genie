
from app.database.dependencies import get_current_user
from fastapi.security import HTTPAuthorizationCredentials
from app.services.security import create_access_token

# Generate a test token for user ID 2
token = create_access_token(2)

# Simulate the Authorization: Bearer header
credentials = HTTPAuthorizationCredentials(
    scheme="Bearer",
    credentials=token
)

# Verify the token
user_id = get_current_user(credentials)

print("Authenticated user ID:", user_id)
