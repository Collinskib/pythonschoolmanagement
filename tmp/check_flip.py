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
    driver.set_window_size(1500, 1150)
    driver.get("http://127.0.0.1:8765/login/")
    wait = WebDriverWait(driver, 20)
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "input#school_code"))).send_keys("DEMO01")
    driver.find_element(By.CSS_SELECTOR, "input#username").send_keys("admin@demo")
    pw = driver.find_element(By.CSS_SELECTOR, "input#passwordInput")
    pw.send_keys("TestPass123")
    pw.submit()
    wait.until(lambda d: "/login/" not in d.current_url)
    driver.get("http://127.0.0.1:8765/students/id-cards/")
    time.sleep(3)
    driver.execute_script("document.getElementById('idCardScene').click()")
    time.sleep(4)
    t = driver.execute_script("return getComputedStyle(document.getElementById('idCardScene')).transform")
    cls = driver.execute_script("return document.getElementById('idCardScene').className")
    print("transform:", t, "| class:", cls)
    driver.save_screenshot("tmp/local_idcards_back.png")
finally:
    driver.quit()
