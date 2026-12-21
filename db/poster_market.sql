-- Local demo only. Run after poster_shops.sql and poster_seafood.sql.
-- Prices, specifications, inventory and offers are sample data.
SET NAMES utf8mb4;
CREATE TEMPORARY TABLE market_seed (
  seq INT AUTO_INCREMENT PRIMARY KEY,
  category VARCHAR(64) NOT NULL, name VARCHAR(128) NOT NULL UNIQUE,
  price DECIMAL(10,2), offer DECIMAL(10,2), stock INT, detail TEXT,
  image_key VARCHAR(128), category_id INT, product_id INT
);

START TRANSACTION;
INSERT INTO poster_shop (id,name)
SELECT 'market','四季鲜选生活馆' WHERE NOT EXISTS (SELECT 1 FROM poster_shop WHERE id='market');

-- Copy facts and reuse the photo files, but keep inventory and offers shop-specific.
INSERT INTO market_seed (category,name,price,offer,stock,detail,image_key)
SELECT c.name,p.name,p.price,
       COALESCE((SELECT s.seckill_price FROM sms_seckill_session s
                 WHERE s.product_id=p.id AND s.is_deleted=0 AND s.seckill_price>0
                 ORDER BY s.end_time DESC,s.id DESC LIMIT 1),ROUND(p.price*0.8,2)),
       60,p.detail,i.url
FROM poster_shop_product sp JOIN pms_product p ON p.id=sp.product_id
JOIN pms_category c ON p.category_id=c.id
JOIN pms_product_img i ON i.id=(SELECT id FROM pms_product_img
    WHERE product_id=p.id AND is_deleted=0 ORDER BY sort,id LIMIT 1)
WHERE sp.shop_id IN ('snacks','seafood') AND p.status=1 AND p.is_deleted=0 AND c.is_deleted=0
ORDER BY p.id;

INSERT INTO market_seed (category,name,price,offer,stock,detail,image_key) VALUES
('休闲零食','烟熏巴旦木',32.90,25.90,60,'净含量 250g；烟熏风味；整粒香脆；适合下午茶分享','market-almond.png'),
('海鲜水产','冷冻扇贝柱',58.90,43.90,45,'净含量 300g；去壳取肉；适合黄油煎制或煮粥；冷冻保存','market-scallop.jpg'),
('海鲜水产','巴沙鱼柳',29.90,21.90,55,'净含量 500g；去皮鱼柳；适合切片煮酸菜鱼；冷冻保存','market-basa.jpg'),
('新鲜水果','粉红佳人苹果',26.90,19.90,70,'净重 1kg；粉红果皮；果肉脆爽；酸甜口感','market-apple.jpg'),
('新鲜水果','鲜摘蓝莓',19.90,14.90,80,'每盒 125g；蓝紫色果实；小盒装；可搭配酸奶和燕麦','market-blueberry.jpg'),
('新鲜水果','鲜红草莓',32.90,24.90,50,'每盒 250g；红色果实；带绿蒂；适合蛋糕装饰或鲜食','market-strawberry.jpg'),
('新鲜水果','香甜香蕉',12.90,8.90,95,'净重 1kg；黄皮香蕉；香甜软糯；适合早餐或奶昔','market-banana.jpg'),
('新鲜水果','哈斯牛油果',29.90,22.90,65,'3 个装；粗糙果皮；成熟后果肉绵密；适合抹吐司或拌沙拉','market-avocado.jpg'),
('新鲜水果','黄柠檬',14.90,9.90,85,'净重 500g；黄色果皮；清酸果香；适合泡水或海鲜调味','market-lemon.jpg'),
('乳制品','安佳全脂纯牛奶',18.90,13.90,90,'每盒 1L；常温纯牛奶；全脂奶香；适合早餐或调制咖啡','market-milk.png'),
('乳制品','安佳草莓覆盆子希腊酸奶',39.90,29.90,50,'4 杯装；草莓与覆盆子风味；质地浓稠；冷藏保存','market-yogurt.png'),
('乳制品','安佳有盐黄油',62.90,49.90,45,'净含量 500g；块状有盐黄油；适合煎制扇贝或涂抹热面包','market-butter.png'),
('乳制品','安佳原味奶油奶酪',33.90,26.90,50,'净含量 250g；原味奶油奶酪；细腻绵滑；适合制作芝士蛋糕','market-cheese.png'),
('乳制品','安佳鲜奶油',29.90,22.90,55,'每瓶 300mL；液态鲜奶油；可打发；适合蛋糕裱花或奶油浓汤','market-cream.png'),
('乳制品','安佳全脂奶粉',109.00,89.00,40,'每袋 1kg；全脂奶粉；袋装；适合冲调或烘焙','market-powder.png');

INSERT INTO pms_category (name,parent_id)
SELECT DISTINCT t.category,0 FROM market_seed t WHERE NOT EXISTS (
  SELECT 1 FROM pms_category c WHERE c.name=t.category AND c.parent_id=0 AND c.is_deleted=0
);
UPDATE market_seed t SET category_id=(
  SELECT MIN(c.id) FROM pms_category c WHERE c.name=t.category AND c.parent_id=0 AND c.is_deleted=0
);
UPDATE market_seed t JOIN pms_product p ON p.category_id=t.category_id AND p.name=t.name
JOIN poster_shop_product sp ON sp.product_id=p.id AND sp.shop_id='market'
SET t.product_id=p.id;

-- Only bind newly inserted product IDs. Never claim an existing product from another store.
SET @last_product=(SELECT COALESCE(MAX(id),0) FROM pms_product);
INSERT INTO pms_product (name,price,stock,detail,category_id,status)
SELECT name,price,stock,detail,category_id,1 FROM market_seed WHERE product_id IS NULL
ORDER BY FIELD(category,'休闲零食','海鲜水产','新鲜水果','乳制品'),seq;
INSERT INTO poster_shop_product (shop_id,product_id)
SELECT 'market',p.id FROM market_seed t JOIN pms_product p
  ON p.category_id=t.category_id AND p.name=t.name AND p.detail=t.detail
WHERE t.product_id IS NULL AND p.id>@last_product;
UPDATE market_seed t JOIN pms_product p ON p.category_id=t.category_id AND p.name=t.name
JOIN poster_shop_product sp ON sp.product_id=p.id AND sp.shop_id='market'
SET t.product_id=p.id WHERE t.product_id IS NULL;
INSERT INTO pms_product_img (product_id,url,sort)
SELECT product_id,image_key,0 FROM market_seed t WHERE NOT EXISTS (
  SELECT 1 FROM pms_product_img i WHERE i.product_id=t.product_id AND i.is_deleted=0
);
INSERT INTO sms_seckill_session (product_id,seckill_price,seckill_stock,start_time,end_time)
SELECT t.product_id,t.offer,15,NOW(),DATE_ADD(NOW(),INTERVAL 30 DAY)
FROM market_seed t JOIN pms_product p ON p.id=t.product_id AND p.is_deleted=0 AND p.status=1
WHERE NOT EXISTS (SELECT 1 FROM sms_seckill_session s
                  WHERE s.product_id=t.product_id AND s.is_deleted=0 AND s.end_time>NOW())
ORDER BY t.product_id;
COMMIT;
DROP TEMPORARY TABLE market_seed;
