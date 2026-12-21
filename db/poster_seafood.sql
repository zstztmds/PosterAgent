-- Local poster demo. Run after poster_shops.sql. All offers and specs are examples.
SET NAMES utf8mb4;
CREATE TEMPORARY TABLE seafood_seed (
  name VARCHAR(128) PRIMARY KEY, price DECIMAL(10,2), offer DECIMAL(10,2),
  stock INT, detail TEXT, image_key VARCHAR(128)
);
INSERT INTO seafood_seed VALUES
('半壳生蚝',59.90,39.90,60,'12 只装；半壳开蚝；适合蒜蓉烤制或清蒸；冷冻保存','seafood-oyster.webp'),
('去皮鱿鱼筒',36.90,26.90,50,'净含量 500g；去皮去内脏；可切圈或切花爆炒；冷冻保存','seafood-squid.webp'),
('整条黄花鱼',42.90,32.90,45,'单条装 400–500g；整鱼带皮；适合清蒸或红烧；冷冻保存','seafood-croaker.webp'),
('去壳虾仁',49.90,35.90,80,'净含量 400g；去头去壳去尾；适合滑蛋或清炒；冷冻保存','seafood-shrimp.png');

START TRANSACTION;
INSERT INTO poster_shop (id,name)
SELECT 'seafood','小渔港海鲜铺' WHERE NOT EXISTS (SELECT 1 FROM poster_shop WHERE id='seafood');
INSERT INTO pms_category (name,parent_id)
SELECT '海鲜水产',0 WHERE NOT EXISTS (
  SELECT 1 FROM pms_category WHERE name='海鲜水产' AND parent_id=0 AND is_deleted=0
);
SET @sea=(SELECT MIN(id) FROM pms_category WHERE name='海鲜水产' AND parent_id=0 AND is_deleted=0);

INSERT INTO pms_product (name,price,stock,detail,category_id,status)
SELECT t.name,t.price,t.stock,t.detail,@sea,1 FROM seafood_seed t
WHERE NOT EXISTS (SELECT 1 FROM pms_product p WHERE p.category_id=@sea AND p.name=t.name AND p.is_deleted=0);
INSERT INTO poster_shop_product (shop_id,product_id)
SELECT 'seafood',p.id FROM seafood_seed t JOIN pms_product p ON p.name=t.name AND p.detail=t.detail
WHERE p.category_id=@sea AND p.is_deleted=0
  AND NOT EXISTS (SELECT 1 FROM poster_shop_product sp WHERE sp.product_id=p.id);
INSERT INTO pms_product_img (product_id,url,sort)
SELECT p.id,t.image_key,0 FROM seafood_seed t JOIN pms_product p ON p.name=t.name
JOIN poster_shop_product sp ON sp.product_id=p.id AND sp.shop_id='seafood'
WHERE p.category_id=@sea AND p.is_deleted=0
  AND NOT EXISTS (SELECT 1 FROM pms_product_img i WHERE i.product_id=p.id AND i.is_deleted=0);
INSERT INTO sms_seckill_session (product_id,seckill_price,seckill_stock,start_time,end_time)
SELECT p.id,t.offer,15,NOW(),DATE_ADD(NOW(), INTERVAL 30 DAY)
FROM seafood_seed t JOIN pms_product p ON p.name=t.name
JOIN poster_shop_product sp ON sp.product_id=p.id AND sp.shop_id='seafood'
WHERE p.category_id=@sea AND p.is_deleted=0 AND p.status=1
  AND NOT EXISTS (SELECT 1 FROM sms_seckill_session s WHERE s.product_id=p.id AND s.is_deleted=0 AND s.end_time>NOW());
COMMIT;
DROP TEMPORARY TABLE seafood_seed;
