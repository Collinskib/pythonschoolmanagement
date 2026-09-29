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
    driver.get("https://cbcsms.elpa.co.ke/dashboard/students")
    wait = WebDriverWait(driver, 30)
    wait.until(EC.presence_of_element_located((By.XPATH, "//*[contains(text(),'ID Cards')]")))
    time.sleep(4)
    tab = driver.find_element(By.XPATH, "//*[normalize-space(text())='ID Cards']")
    tab.click()
    time.sleep(6)
    print("url:", driver.current_url)
    driver.save_screenshot("tmp/prod_idcards.png")
    with open("tmp/prod_idcards.html", "w") as f:
        f.write(driver.page_source)
    for el in driver.find_elements(By.CSS_SELECTOR, "button, [role=tab], a, select, input"):
        t = (el.text or el.get_attribute("placeholder") or el.get_attribute("value") or "").strip()
        if t and len(t) < 60:
            print("CTL:", repr(t))
finally:
    driver.quit()
