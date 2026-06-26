import gzip
import urllib.request
import io
import sys

logs = {
    "spyder_i386": "https://autopkgtest.ubuntu.com/results/autopkgtest-stonking/stonking/i386/s/spyder/20260622_114101_9b2be@/log.gz",
    "trollimage_amd64": "https://autopkgtest.ubuntu.com/results/autopkgtest-stonking/stonking/amd64/t/trollimage/20260622_141309_e3402@/log.gz",
    "willow_amd64": "https://autopkgtest.ubuntu.com/results/autopkgtest-stonking/stonking/amd64/w/willow/20260622_141333_c6628@/log.gz"
}

for name, url in logs.items():
    print(f"=== {name} ===")
    try:
        req = urllib.request.urlopen(url)
        compressed = req.read()
        f = io.BytesIO(compressed)
        with gzip.GzipFile(fileobj=f) as g:
            content = g.read().decode('utf-8')
            lines = content.splitlines()
            for line in lines[-200:]:
                print(line)
    except Exception as e:
        print(f"Error {url}: {e}")
