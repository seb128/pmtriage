import urllib.request
import re

urls = [
    "https://autopkgtest.ubuntu.com/packages/s/spyder/stonking/armhf",
    "https://autopkgtest.ubuntu.com/packages/s/spyder/stonking/i386",
    "https://autopkgtest.ubuntu.com/packages/s/spyder/stonking/amd64",
    "https://autopkgtest.ubuntu.com/packages/s/spyder/stonking/arm64",
    "https://autopkgtest.ubuntu.com/packages/t/trollimage/stonking/amd64",
    "https://autopkgtest.ubuntu.com/packages/t/trollimage/stonking/ppc64el",
    "https://autopkgtest.ubuntu.com/packages/w/willow/stonking/amd64",
    "https://autopkgtest.ubuntu.com/packages/w/willow/stonking/amd64v3",
    "https://autopkgtest.ubuntu.com/packages/w/willow/stonking/arm64",
    "https://autopkgtest.ubuntu.com/packages/w/willow/stonking/armhf",
    "https://autopkgtest.ubuntu.com/packages/w/willow/stonking/i386",
    "https://autopkgtest.ubuntu.com/packages/w/willow/stonking/ppc64el",
    "https://autopkgtest.ubuntu.com/packages/w/willow/stonking/s390x"
]

for url in urls:
    try:
        req = urllib.request.urlopen(url)
        html = req.read().decode('utf-8')
        print(f"\nURL: {url}")
        
        # very rudimentary parsing of the table rows
        rows = re.findall(r'<tr.*?</tr>', html, re.DOTALL | re.IGNORECASE)
        for row in rows[:5]:
            if 'pillow/12.2.0-1' in row or '12.2.0-1' in row:
                if 'pass' in row.lower():
                    print("  -> PASS")
                elif 'fail' in row.lower():
                    print("  -> FAIL")
                elif 'running' in row.lower():
                    print("  -> RUNNING")
                else:
                    print("  -> UNKNOWN STATE")
    except Exception as e:
        print(f"Error {url}: {e}")
