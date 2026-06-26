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
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req) as response:
            html = response.read().decode('utf-8')
            m = re.search(r'class="fa fa-.*? (pass|fail|running)"', html)
            if m:
                print(f"{url.split('/')[-1]} ({url.split('/')[-3]}): {m.group(1)}")
            else:
                print(f"{url.split('/')[-1]} ({url.split('/')[-3]}): unknown")
    except Exception as e:
        print(f"{url.split('/')[-1]}: error {e}")
