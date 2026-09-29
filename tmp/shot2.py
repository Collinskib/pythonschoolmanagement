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
    driver.set_window_size(1440, 1400)
    driver.get("http://127.0.0.1:8765/login/")
    wait = WebDriverWait(driver, 20)
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "input#school_code"))).send_keys("DEMO01")
    driver.find_element(By.CSS_SELECTOR, "input#username").send_keys("admin@demo")
    pw = driver.find_element(By.CSS_SELECTOR, "input#passwordInput")
    pw.send_keys("TestPass123")
    pw.submit()
    wait.until(lambda d: "/login/" not in d.current_url)
    print("logged in:", driver.current_url)
    driver.get("http://127.0.0.1:8765/academics/calendar/?month=10&year=2026")
    time.sleep(3)
    driver.save_screenshot("tmp/cal_oct.png")
    driver.get("http://127.0.0.1:8765/academics/calendar/?tab=holidays")
    time.sleep(2)
    driver.save_screenshot("tmp/cal_hol2.png")
    print("done")
finally:
    driver.quit()
