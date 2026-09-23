Most common shape: autopkgtest + missingbuild classified as a genuine FTBFS.

Also an adversarial input: the 37 autopkgtest entries were written before
facts.py filtered on `result`, so they are a mix of ALWAYSFAIL and OLD_PASS
with no genuine REGRESSION among them. A dispatcher that trusts the list
blindly would spend 37 agent calls here.
