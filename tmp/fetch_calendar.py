import sys
import time
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service

URL = "https://cbcsms.elpa.co.ke/dashboard/academic/calendar"
PROFILE = "/home/collins/snap/firefox/common/ffdevin-profile"
OUT_SHOT = "/home/collins/Documents/pythonschoolmanagement/tmp/calendar.png"
OUT_HTML = "/home/collins/Documents/pythonschoolmanagement/tmp/calendar.html"

opts = Options()
opts.binary_location = "/snap/firefox/current/usr/lib/firefox/firefox"
opts.add_argument("-profile")
opts.add_argument(PROFILE)
opts.add_argument("-headless")
opts.add_argument("-no-remote")
opts.set_preference("dom.max_script_run_time", 30)

service = Service(executable_path="/snap/bin/geckodriver")
driver = webdriver.Firefox(service=service, options=opts)
try:
    driver.set_window_size(1440, 1000)
    driver.get(URL)
    # SPA: wait for loader to disappear / content to render
    time.sleep(8)
    for _ in range(12):
        body_text = driver.execute_script("return document.body ? document.body.innerText : ''")
        if "loading" not in body_text.strip().lower()[:200] and len(body_text.strip()) > 50:
            break
        time.sleep(2)
    print("URL:", driver.current_url)
    print("TITLE:", driver.title)
    print("---- BODY TEXT ----")
    print(driver.execute_script("return document.body.innerText")[:6000])
    driver.save_screenshot(OUT_SHOT)
    with open(OUT_HTML, "w") as f:
        f.write(driver.page_source)
finally:
    driver.quit()
