-- Local demo. Run after mall.sql and poster_laptops.sql.
-- Prices, stock, campaign dates and shop names are fictional.
SET NAMES utf8mb4;
CREATE TABLE IF NOT EXISTS poster_shop (
  id VARCHAR(32) PRIMARY KEY,
  name VARCHAR(64) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS poster_shop_product (
  shop_id VARCHAR(32) NOT NULL,
  product_id INT NOT NULL,
  PRIMARY KEY (shop_id, product_id),
  UNIQUE KEY one_owner (product_id),
  FOREIGN KEY (shop_id) REFERENCES poster_shop(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

START TRANSACTION;
INSERT INTO poster_shop (id,name)
SELECT 'digital','小周数码铺' WHERE NOT EXISTS (SELECT 1 FROM poster_shop WHERE id='digital');
INSERT INTO poster_shop (id,name)
SELECT 'snacks','阿梨零食铺' WHERE NOT EXISTS (SELECT 1 FROM poster_shop WHERE id='snacks');
INSERT INTO poster_shop_product (shop_id,product_id)
SELECT 'digital',p.id FROM pms_product p JOIN pms_category c ON c.id=p.category_id
WHERE c.name='笔记本' AND c.parent_id=0 AND c.is_deleted=0 AND p.is_deleted=0
  AND NOT EXISTS (SELECT 1 FROM poster_shop_product sp WHERE sp.product_id=p.id);

INSERT INTO pms_category (name,parent_id)
SELECT '休闲零食',0 WHERE NOT EXISTS (
  SELECT 1 FROM pms_category WHERE name='休闲零食' AND parent_id=0 AND is_deleted=0
);
SET @snacks=(SELECT MIN(id) FROM pms_category WHERE name='休闲零食' AND parent_id=0 AND is_deleted=0);
CREATE TEMPORARY TABLE poster_snack_seed (
  name VARCHAR(128) PRIMARY KEY, price DECIMAL(10,2), offer DECIMAL(10,2),
  stock INT, detail TEXT, image_key VARCHAR(128)
);
INSERT INTO poster_snack_seed VALUES
('乐事黄瓜味薯片',6.90,4.90,90,'清爽黄瓜味；酥脆马铃薯片；净含量 70g；绿色袋装','snack-lays-cucumber-70.jpg'),
('大白兔奶糖',23.90,18.90,50,'经典奶香；软韧口感；净含量 227g；红白蓝兔子包装','snack-white-rabbit-227.png'),
('格力高百奇巧克力棒',8.90,6.90,60,'巧克力味涂层；细长饼干棒；净含量 55g；红色盒装','snack-pocky-55.jpg'),
('旺旺雪饼',12.90,9.90,65,'香甜糖霜；松脆米饼；净含量 150g；透明袋装','snack-shelly-150.jpg'),
('旺旺仙贝',10.90,8.90,70,'经典原味；酥脆米饼；净含量 112g；独立小包装','snack-senbei-112.jpg');
INSERT INTO pms_product (name,price,stock,detail,category_id,status)
SELECT t.name,t.price,t.stock,t.detail,@snacks,1 FROM poster_snack_seed t
WHERE NOT EXISTS (SELECT 1 FROM pms_product p WHERE p.name=t.name AND p.category_id=@snacks AND p.is_deleted=0);
INSERT INTO poster_shop_product (shop_id,product_id)
SELECT 'snacks',p.id FROM poster_snack_seed t JOIN pms_product p ON p.name=t.name
WHERE p.category_id=@snacks AND p.is_deleted=0
  AND NOT EXISTS (SELECT 1 FROM poster_shop_product sp WHERE sp.product_id=p.id);
INSERT INTO pms_product_img (product_id,url,sort)
SELECT p.id,t.image_key,0 FROM poster_snack_seed t JOIN pms_product p ON p.name=t.name
JOIN poster_shop_product sp ON sp.product_id=p.id AND sp.shop_id='snacks'
WHERE p.category_id=@snacks AND p.is_deleted=0
  AND NOT EXISTS (SELECT 1 FROM pms_product_img i WHERE i.product_id=p.id AND i.is_deleted=0);
INSERT INTO sms_seckill_session (product_id,seckill_price,seckill_stock,start_time,end_time)
SELECT p.id,t.offer,15,NOW(),DATE_ADD(NOW(), INTERVAL 30 DAY)
FROM poster_snack_seed t JOIN pms_product p ON p.name=t.name
JOIN poster_shop_product sp ON sp.product_id=p.id AND sp.shop_id='snacks'
WHERE p.category_id=@snacks AND p.is_deleted=0
  AND NOT EXISTS (SELECT 1 FROM sms_seckill_session s WHERE s.product_id=p.id AND s.is_deleted=0 AND s.end_time>NOW());
DROP TEMPORARY TABLE poster_snack_seed;
COMMIT;
