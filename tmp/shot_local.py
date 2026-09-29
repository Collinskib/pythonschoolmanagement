import time, sys
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.common.by import By

BASE = "http://127.0.0.1:8765"

opts = Options()
opts.binary_location = "/snap/firefox/current/usr/lib/firefox/firefox"
opts.add_argument("-headless")
service = Service(executable_path="/snap/bin/geckodriver")
driver = webdriver.Firefox(service=service, options=opts)
try:
    driver.set_window_size(1440, 1400)
    driver.get(BASE + "/login/")
    time.sleep(2)
    # find username/password fields generically
    user_field = driver.find_element(By.CSS_SELECTOR, "input#username")
    pass_field = driver.find_element(By.CSS_SELECTOR, "input#passwordInput")
    driver.find_element(By.CSS_SELECTOR, "input#school_code").send_keys("DEMO01")
    user_field.send_keys("admin@demo")
    pass_field.send_keys("TestPass123")
    pass_field.submit()
    time.sleep(4)
    print("after login:", driver.current_url)

    for name, url in [
        ("calendar", "/academics/calendar/"),
        ("cal_sessions", "/academics/calendar/?tab=sessions"),
        ("cal_events", "/academics/calendar/?tab=events"),
        ("cal_holidays", "/academics/calendar/?tab=holidays"),
    ]:
        driver.get(BASE + url)
        time.sleep(3)
        driver.save_screenshot(f"/home/collins/Documents/pythonschoolmanagement/tmp/{name}.png")
        print(name, "->", driver.current_url, "|", driver.title)
finally:
    driver.quit()
