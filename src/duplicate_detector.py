from .database import get_duplicate_groups

def print_report():
    duplicate_groups = get_duplicate_groups()

    if not duplicate_groups:
        print("No exact duplicates found.")
        return

    total_wasted_bytes = 0
    print(f"Found {len(duplicate_groups)} duplicate group(s):\n")

    for group in duplicate_groups:
        print(f"'{group['name']}' — {group['size']} bytes — {group['copies']} copies:")
        for file_id, name, modified in zip(group['ids'], group['names'], group['modified_times']):
            print(f"    {name} | id={file_id} | modified {modified}")

        total_wasted_bytes += group['size'] * (group['copies'] - 1)
        print()

    print(f"Total space you could reclaim: {total_wasted_bytes / (1024*1024):.2f} MB")

if __name__ == '__main__':
    print_report()