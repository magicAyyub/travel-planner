# Travel Planner 

Create the database I will use throught the project, which can be replaced by cloud provider like NeonDB just by replacing the `DATABASE_URL` variable in the `.env`file.

```bash
docker run -d --name travel_db \
  -e POSTGRES_PASSWORD=root \
  -e POSTGRES_DB=travel_db \
  -p 5433:5432 postgres:16
```

The database can be deleted by using :

```bash
docker stop travel_db & docker rm travel_db
```