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
    time.sleep(10)
    for tab in ["Analytics", "Insights", "Operations", "Settings"]:
        try:
            el = driver.find_element(By.XPATH, f"//*[normalize-space(text())='{tab}' and (self::button or self::a or self::*[@role='tab'])]")
            el.click()
            time.sleep(5)
            driver.save_screenshot(f"tmp/prod_fin_{tab.lower()}.png")
            with open(f"tmp/prod_fin_{tab.lower()}.html", "w") as f:
                f.write(driver.page_source)
            print("captured:", tab, "->", driver.current_url)
        except Exception as e:
            print("FAILED:", tab, e)
finally:
    driver.quit()
