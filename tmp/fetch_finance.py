import time
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

opts = Options()
opts.binary_location = "/snap/firefox/current/usr/lib/firefox/firefox"
opts.add_argument("--headless")
opts.profile = "/home/collins/snap/firefox/common/ffdevin-profile"
driver = webdriver.Firefox(options=opts)
try:
    driver.set_window_size(1600, 1600)
    driver.get("https://cbcsms.elpa.co.ke/dashboard/finance/fee-dashboard")
    wait = WebDriverWait(driver, 40)
    wait.until(lambda d: "/login" not in d.current_url)
    time.sleep(12)
    print("url:", driver.current_url)
    print("title:", driver.title)
    driver.save_screenshot("tmp/prod_finance.png")
    with open("tmp/prod_finance.html", "w") as f:
        f.write(driver.page_source)
    # enumerate controls/links
    for el in driver.find_elements(By.CSS_SELECTOR, "button, [role=tab], a"):
        t = el.text.strip()
        if t and len(t) < 60:
            print("CTL:", repr(t))
finally:
    driver.quit()
