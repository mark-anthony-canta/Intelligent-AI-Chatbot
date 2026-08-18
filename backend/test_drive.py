from drive_tools import list_drive_files

files = list_drive_files()
print(f"Found {len(files)} readable file(s):")
for item in files:
    print(f"- {item['path']} [{item['id']}]")
