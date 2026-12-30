import os

import torch
from torch.nn import Module, Linear, ReLU, Sequential, MSELoss
from torch.optim import Adam
from torch.utils.data import DataLoader


class LoteriaNNTorch(Module):

    def __init__(self, input_size: int = 6, hidden_size: int = 60, output_size: int = 1, layers: int = 1):
        super(LoteriaNNTorch, self).__init__()
        layers = max(1, int(layers))

        camadas = []
        in_features = input_size
        for _ in range(layers):
            camadas.append(Linear(in_features=in_features, out_features=hidden_size))
            camadas.append(ReLU())
            in_features = hidden_size
        camadas.append(Linear(in_features=hidden_size, out_features=output_size))

        self.network = Sequential(*camadas)

    def export_network(self, path):
        os.makedirs(path, exist_ok=True)
        torch.save(self.state_dict(), os.path.join(path, "state_network"))

    def forward(self, x):
        return self.network(x)

    def calibrate_loss(self,
                       data_train,
                       epochs: int = 1000,
                       learning_rate=1e-1,
                       weight_decay=1e-5,
                       device=None,
                       progresso_a_cada: int = 50):
        device = device or torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.to(device)

        loader = DataLoader(dataset=data_train, batch_size=50, shuffle=True)
        criterion = MSELoss()
        optimizer = Adam(self.parameters(), lr=learning_rate, weight_decay=weight_decay)
        progresso_a_cada = max(1, int(progresso_a_cada))

        for epoch in range(epochs):
            self.train()
            perda_total = 0.0

            for x_data, y_data in loader:
                x_data = x_data.to(device)
                y_data = y_data.to(device)

                optimizer.zero_grad()
                predict = self(x_data)
                loss = criterion(predict, y_data)
                loss.backward()
                optimizer.step()

                perda_total += loss.item()

            media = perda_total / len(loader) if len(loader) > 0 else 0.0

            if epoch == 0 or (epoch + 1) % progresso_a_cada == 0 or epoch == epochs - 1:
                print(f"Época: {epoch + 1}/{epochs} -- Loss: {media:.6f}")
