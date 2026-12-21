-- Development fixtures. Hardware source: abhinavflac/laptops-specs-dataset
-- commit 79f2b96d4382598eb31f230e278b01a18b117176, data/raw/laptops_raw.csv.
-- Prices (CNY), stock and the launch-relative promotion are local test values.
SET NAMES utf8mb4;
START TRANSACTION;
INSERT INTO pms_category (name, parent_id)
SELECT '笔记本', 0 WHERE NOT EXISTS (
    SELECT 1 FROM pms_category WHERE name='笔记本' AND parent_id=0 AND is_deleted=0
);
SET @laptop_category = (SELECT MIN(id) FROM pms_category WHERE name='笔记本' AND parent_id=0 AND is_deleted=0);

CREATE TEMPORARY TABLE poster_import (
    name VARCHAR(128) PRIMARY KEY, price DECIMAL(10,2), stock INT, detail TEXT, image_key VARCHAR(128)
);
INSERT INTO poster_import VALUES
('Lenovo Legion Pro 5 16IAX10 83F3007CIN',9999.00,20,
 '32GB DDR5 内存；NVIDIA GeForce RTX 5060 8GB；Intel Core Ultra 7 255HX；1TB SSD；16 英寸 2560×1600 屏幕',
 'lenovo-legion-83f3007cin.webp'),
('HP Victus 15-fa2303tx',5999.00,25,
 '24GB DDR5 内存；NVIDIA GeForce RTX 3050 6GB；Intel Core i5-14450HX；512GB SSD；15.6 英寸 1920×1080 屏幕',
 'hp-victus-15-fa2303tx.webp'),
('ASUS Vivobook Go 15 E1504FA-BQ2343WS',3299.00,30,
 '16GB LPDDR5 内存；AMD Radeon 核显；AMD Ryzen 3 7320U；512GB SSD；15.6 英寸 1920×1080 屏幕',
 'asus-vivobook-bq2343ws.webp');

INSERT INTO pms_product (name, price, stock, detail, category_id, status)
SELECT t.name,t.price,t.stock,t.detail,@laptop_category,1 FROM poster_import t
WHERE NOT EXISTS (SELECT 1 FROM pms_product p WHERE p.name=t.name AND p.category_id=@laptop_category AND p.is_deleted=0);
INSERT INTO pms_product_img (product_id,url,sort)
SELECT p.id,t.image_key,0 FROM poster_import t
JOIN pms_product p ON p.name=t.name AND p.category_id=@laptop_category AND p.is_deleted=0
WHERE NOT EXISTS (SELECT 1 FROM pms_product_img i WHERE i.product_id=p.id AND i.url=t.image_key AND i.is_deleted=0);

SET @legion = (SELECT MIN(id) FROM pms_product WHERE name='Lenovo Legion Pro 5 16IAX10 83F3007CIN' AND category_id=@laptop_category AND is_deleted=0);
INSERT INTO sms_seckill_session (product_id,seckill_price,seckill_stock,start_time,end_time)
SELECT @legion,8999.00,5,NOW(),DATE_ADD(NOW(), INTERVAL 7 DAY)
WHERE NOT EXISTS (SELECT 1 FROM sms_seckill_session WHERE product_id=@legion AND is_deleted=0);
DROP TEMPORARY TABLE poster_import;
COMMIT;
