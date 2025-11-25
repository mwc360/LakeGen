def to_unix_path(path_str) -> str:
    # Handle Windows drive letters and backslashes
    result = path_str.replace('\\', '/')
    
    # Remove Windows drive letters (C:, D:, etc.)
    if len(result) >= 2 and result[1] == ':':
        result = result[2:]
    
    # Ensure it starts with '/'
    if not result.startswith('/'):
        result = '/' + result
        
    return result